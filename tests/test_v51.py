"""Data safety and desktop improvements, using fictional accounts only."""
import base64
import json
from pathlib import Path
import queue
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import steam_ban_manager as main
import steam_login
from test_desktop_ui import close_app

SAFE = dict(NumberOfGameBans=0, CommunityBanned=False, EconomyBan='none')


class StorageImprovementsTest(unittest.TestCase):
    def test_plaintext_migration_is_encrypted_on_disk_and_preserves_password(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'accounts.sqlite3'
            raw = sqlite3.connect(path)
            raw.execute("CREATE TABLE accounts(id INTEGER PRIMARY KEY, account_name TEXT, steam_id TEXT UNIQUE, note TEXT, password TEXT, imported_at TEXT, last_login_at TEXT, last_logout_at TEXT, vac_banned INTEGER, vac_count INTEGER, days_since_last_ban INTEGER, game_bans INTEGER, community_banned INTEGER, economy_ban TEXT, pubg_assessment TEXT, api_bans_json TEXT, checked_at TEXT, status TEXT, query_error TEXT)")
            raw.execute("INSERT INTO accounts(id,account_name,steam_id,note,password,status,query_error) VALUES(1,'demo','76561198000000001','','unique-test-secret-78429','未查询','')")
            raw.commit();raw.close()
            store = main.AccountStore(path)
            try:
                self.assertEqual(store.account_password(1), 'unique-test-secret-78429')
                raw = sqlite3.connect(path)
                encrypted = raw.execute('SELECT password FROM accounts').fetchone()[0]
                raw.close()
                self.assertTrue(encrypted.startswith('dpapi-v1:'))
                self.assertNotIn(b'unique-test-secret-78429', path.read_bytes())
                self.assertTrue(list((path.parent / 'backups').glob('*.pubgbackup')))
                store.upsert_account('demo','76561198000000001','','second-secret')
                self.assertEqual(store.account_password(1),'second-secret')
                self.assertEqual(list(store.export_account_rows())[0][3],'second-secret')
                self.assertFalse(store.delete_wrong_password_account(1,'outdated','demo'))
                self.assertTrue(store.delete_wrong_password_account(1,'second-secret','demo'))
            finally:
                store.close()

    def test_encrypted_backup_restore_and_invalid_input_preserve_current_data(self):
        with tempfile.TemporaryDirectory() as folder:
            store = main.AccountStore(Path(folder) / 'accounts.sqlite3')
            try:
                first = store.upsert_account('demo','76561198000000001','','sensitive-restore-password')
                store.save_result(first,SAFE)
                backup = store.create_backup('manual')
                self.assertNotIn(b'sensitive-restore-password',backup.read_bytes())
                store.delete_accounts([first])
                self.assertEqual(store.count_accounts(),0)
                store.restore_backup(backup)
                self.assertEqual(store.account_password(first),'sensitive-restore-password')
                self.assertEqual(store.count_accounts('safe'),1)
                bad = Path(folder) / 'invalid.pubgbackup';bad.write_bytes(b'invalid')
                with self.assertRaises((ValueError,main.KeyStorageError,sqlite3.Error)):
                    store.restore_backup(bad)
                self.assertEqual(store.count_accounts(),1)
            finally:
                store.close()

    def test_cached_safe_result_survives_cancel_and_failure_and_search_is_literal(self):
        with tempfile.TemporaryDirectory() as folder:
            store = main.AccountStore(Path(folder) / 'accounts.sqlite3')
            try:
                first = store.upsert_account('demo_100%','76561198000000001','','test')
                other = store.upsert_account('other','76561198000000002','','test')
                store.save_result(first,SAFE)
                with store.connection:
                    store.connection.execute("UPDATE accounts SET status='已取消' WHERE id=?",(first,))
                self.assertEqual(store.count_accounts('safe'),1)
                self.assertEqual(store.list_accounts_page(0,10,'all','100%')[1],1)
                self.assertEqual(store.list_accounts_page(0,10,'all','000002')[0][0]['id'],other)
                store.save_result(first,None,'network error')
                row=store.connection.execute('SELECT * FROM accounts WHERE id=?',(first,)).fetchone()
                self.assertEqual(main.ban_label_for_row(row),'未封禁')
                self.assertEqual(row['status'],'查询失败')
            finally:
                store.close()


class LoginImprovementsTest(unittest.TestCase):
    def test_ban_request_cancel_does_not_wait_for_blocked_socket(self):
        cancel=threading.Event();release=threading.Event()
        def blocked(*_args,**_kwargs):
            release.wait(2)
            raise OSError('synthetic')
        try:
            with patch.object(main,'urlopen',side_effect=blocked):
                timer=threading.Timer(.12,cancel.set);timer.start()
                begin=time.monotonic()
                with self.assertRaisesRegex(main.SteamApiFatalError,'取消'):
                    main.request_player_bans('fictional-key',['76561198000000001'],cancel)
                self.assertLess(time.monotonic()-begin,.8)
                timer.join()
        finally:
            release.set()
    def test_launch_never_places_password_in_process_arguments(self):
        with patch.object(steam_login.subprocess,'Popen') as launch:
            steam_login.launch_login('steam.exe','demo','do-not-expose')
        args=launch.call_args.args[0]
        self.assertNotIn('do-not-expose',args)
        self.assertIn('demo',args)

    def test_authentication_cancel_returns_without_waiting_for_blocked_request(self):
        cancel=threading.Event();release=threading.Event();started=threading.Event()
        def blocked(*args,**kwargs):
            started.set();release.wait(2);raise OSError('synthetic')
        try:
            with patch.object(steam_login,'urlopen',side_effect=blocked):
                timer=threading.Timer(.12,cancel.set);timer.start()
                begin=time.monotonic()
                with self.assertRaises(steam_login.LoginAutomationCancelled):
                    steam_login._auth_json(object(),cancel_event=cancel)
                self.assertLess(time.monotonic()-begin,.8)
                timer.join()
        finally:
            release.set()

    def test_update_endpoint_belongs_to_this_project(self):
        self.assertEqual(main.GITHUB_REPOSITORY,'Miao9201/PUBG-Account-Manager')

    def test_safe_submission_uses_stdin_and_rejects_unverified_windows(self):
        with patch.object(steam_login, '_window_process_image', return_value='unrelated.exe'), \
             patch.object(steam_login, '_is_expected_steam_process_image', return_value=False), \
             patch.object(steam_login.subprocess, 'run') as run:
            self.assertFalse(steam_login.submit_login_form(123, 'steam.exe', 'demo', 'secret'))
            run.assert_not_called()
        with patch.object(steam_login, '_window_process_image', return_value='steam.exe'), \
             patch.object(steam_login, '_is_expected_steam_process_image', return_value=True), \
             patch.object(steam_login.subprocess, 'run') as run:
            run.return_value.returncode=0
            self.assertTrue(steam_login.submit_login_form(123, 'steam.exe', 'demo', 'unique-sensitive-password'))
            self.assertNotIn('unique-sensitive-password', ' '.join(run.call_args.args[0]))
            self.assertEqual(json.loads(run.call_args.kwargs['input'])['password'],'unique-sensitive-password')

    def test_unfinished_login_does_not_record_successful_login_time(self):
        app=main.SteamBanApp.__new__(main.SteamBanApp);app.events=queue.Queue()
        with patch.object(steam_login,'shutdown_steam',return_value=True), \
             patch.object(steam_login,'write_auto_login'),patch.object(steam_login,'apply_login_tweaks'), \
             patch.object(steam_login,'launch_login'), \
             patch.object(steam_login,'automate_steam_login',return_value='登录未完成：需要官方验证'):
            app._steam_login_worker('steam.exe','demo','76561198000000001','synthetic',1)
        kind,payload=app.events.get_nowait()
        self.assertEqual(kind,'steam_login_done')
        self.assertIsNone(payload[1])


class DesktopImprovementsTest(unittest.TestCase):
    def test_search_partial_updates_cancellation_and_backup_controls(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(main,'application_data_directory',return_value=Path(folder)), \
             patch.object(main,'collect_legacy_account_databases',return_value=[]), \
             patch.object(main.SteamBanApp,'check_for_updates'):
            root=main.ttk.Window(themename='flatly');root.withdraw()
            app=main.SteamBanApp(root)
            try:
                ids=[app.store.upsert_account(f'demo_{i}',str(76561198000000000+i),'','synthetic') for i in range(1,101)]
                app.refresh_table();app.view.select_page('query');root.deiconify();root.update()
                app.tree.yview_moveto(.4);root.update()
                position=app.tree.yview()[0]
                app.query_states[ids[0]]='正在查询'
                app.events.put(('result_batch',[(ids[0],SAFE,'')]))
                with patch.object(app.tree,'delete',wraps=app.tree.delete) as remove:
                    app._drain_events()
                    remove.assert_not_called()
                self.assertAlmostEqual(app.tree.yview()[0],position,places=2)
                self.assertEqual(app.tree.set(str(ids[0]),'pubg'),'未封禁')
                app.api_key_var.set('test');app.remember_key_var.set(False)
                app.checked_ids={ids[0],ids[1]}
                with patch.object(main.threading,'Thread'):
                    app.start_query()
                self.assertEqual(str(app.backup_accounts_button['state']),'disabled')
                app.events.put(('query_cancelled',(0,2)));app._drain_events()
                self.assertEqual(app.tree.set(str(ids[0]),'query_status'),'已取消')
                self.assertEqual(app.tree.set(str(ids[0]),'pubg'),'未封禁')
                app.search_var.set('demo_100');app._apply_search()
                self.assertEqual(app.tree.get_children(),(str(ids[-1]),))
                self.assertFalse(app.checked_ids)
                app.view.select_page('settings');root.geometry('1020x680');root.update()
                for widget in (app.backup_accounts_button,app.restore_accounts_button):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertLessEqual(widget.winfo_y()+widget.winfo_height(),widget.master.winfo_height())
                    self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),root.winfo_rooty()+root.winfo_height())
            finally:
                if app.query_running:
                    app.events.put(('query_cancelled',(0,app.query_total)));app._drain_events()
                close_app(app)


if __name__=='__main__':
    unittest.main()
