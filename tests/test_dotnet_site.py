"""ASP.NET Core websites: found, their secrets kept out of the packed files, and their folder kept between versions."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import dotnet_site as ds, exe_build, launcher  # noqa: E402
from h2e.backends import registry  # noqa: E402
from h2e.recipes import BuildError  # noqa: E402
from test_dotnet_projects import XUNIT3, project  # noqa: E402
from test_missing_packages import Folder  # noqa: E402

WEB, WASM = 'Microsoft.NET.Sdk.Web', 'Microsoft.NET.Sdk.BlazorWebAssembly'


class Finding(Folder):
    def names(self):
        return [(c['name'], c['kind']) for c in registry.inspect_folder(self.root)['candidates'] if c['backendId'] == 'aspnet']

    def test_the_site_of_a_solution(self):
        self.write({'src/Shop.Web/Shop.Web.csproj': project(sdk=WEB, extra='<ItemGroup><ProjectReference Include="..\\Shop.Client\\Shop.Client.csproj" />'
                                                            '<ProjectReference Include="..\\Shop.Data\\Shop.Data.csproj" /></ItemGroup>'),
                    'src/Shop.Web/wwwroot/index.html': 'x', 'src/Shop.Client/Shop.Client.csproj': project(sdk=WASM),
                    'src/Shop.Data/Shop.Data.csproj': project(extra='<ItemGroup><PackageReference Include="Npgsql" /></ItemGroup>'),
                    'src/Host/Host.csproj': project('Exe', '<Sdk Name="Aspire.AppHost.Sdk" />'),
                    'tests/Shop.Tests/Shop.Tests.csproj': project('Exe', XUNIT3)})
        seen = registry.inspect_folder(self.root)['candidates']
        self.assertEqual([(c['backendId'], c['name']) for c in seen[:-1]], [('aspnet', 'Shop.Web')])
        self.assertIn('PostgreSQL', ' '.join(seen[0]['warnings'] + seen[0]['targetRequirements']))

    def test_the_site_with_pages_comes_first(self):
        self.write({'A.Views/A.Views.csproj': project('Library', sdk=WEB), 'Api/Api.csproj': project(sdk=WEB), 'Web/Pages/Index.cshtml': 'x',
                    'Web/Web.csproj': "<Project Sdk='Microsoft.NET.Sdk.Web'><!-- <PackageReference Include=\"xunit\" /> --></Project>",
                    'E2E/E2E.csproj': project(sdk=WEB, extra='<ItemGroup><ProjectReference Include="..\\Web\\Web.csproj" /></ItemGroup>')})
        self.assertEqual([n for n, _ in self.names()], ['Web', 'Api', 'E2E'])

    def test_a_blazor_site_without_a_server(self):
        self.write({'App.csproj': project(sdk=WASM)})
        self.assertEqual(self.names(), [('App', 'wasm')])

    def test_sites_of_the_normal_sdk(self):
        self.write({'App.csproj': project('Exe', '<ItemGroup><FrameworkReference Include="Microsoft.AspNetCore.App" /></ItemGroup>')})
        self.assertEqual(self.names(), [('App', 'web')])


class Settings(Folder):
    def test_comments_and_commas(self):
        self.write({'a.json': '\ufeff{ // note\n "Url": "http://x//y", /* z */ "List": [1, true, null,], }'})
        self.assertEqual(ds.flatten(ds.read_json(os.path.join(self.root, 'a.json'))), {'Url': 'http://x//y', 'List__0': '1', 'List__1': 'true'})
        self.write({'b.json': '{'})
        self.assertIsNone(ds.read_json(os.path.join(self.root, 'b.json')))

    def test_only_names_leave_and_developer_values_start_unticked(self):
        self.write({'A.csproj': project(sdk=WEB, extra='<PropertyGroup><UserSecretsId>abc-1</UserSecretsId></PropertyGroup>'),
                    'appsettings.json': json.dumps({'ConnectionStrings': {'Main': 'Host=db;Password=hunter-zebra'}, 'Title': 'Shop', 'Empty': ''}),
                    'appsettings.Development.json': json.dumps({'Title': 'Shop dev', 'Empty': 'filled', 'Logging': {'Level': 'Debug'}}),
                    'appsettings.Development.local.json': json.dumps({'ConnectionStrings': {'Owner': 'Host=pc;Password=other-lion'}}),
                    'roaming/Microsoft/UserSecrets/abc-1/secrets.json': json.dumps({'Mail:ApiKey': 'k-123456789'})})
        with mock.patch.dict(os.environ, {'APPDATA': os.path.join(self.root, 'roaming')}):
            found = ds.settings(self.root, 'A.csproj')
            shown = registry.inspect_folder(self.root)['candidates'][0]
        self.assertEqual({v['name']: v['off'] for v in shown['env']['vars']},
                         {'ConnectionStrings__Main': False, 'Empty': True, 'ConnectionStrings__Owner': True, 'Mail__ApiKey': True})
        for value in found['values'].values():
            self.assertNotIn(value, json.dumps(shown['env']))
        self.assertNotIn('hunter', json.dumps(shown))

    def test_what_counts_as_secret(self):
        for name, value, want in (('ConnectionStrings__A', 'Data Source=app.db', False), ('X', 'Server=a;Pwd=b', True), ('Jwt__Secret', 'abcdef', True),
                                  ('Identity__RequirePassword', 'true', False), ('Password', '', False), ('Db', 'postgres://u:p@h/d', True), ('Jwt__Key', 'zebra', True), ('Stripe__SecretKey', 'x1', True),
                                  ('Smtp__Pass', 'x', True), ('Secrets__0', 'x', True), ('Pin__Password', '123456', True), ('Cache', 'redis://:pw@h', True),
                                  ('Blob', 'https://a/b?sv=1&sig=abc', True), ('Title', 'Monkey', False), ('Monkey', 'x', False), ('Port', '8080', False)):
            self.assertEqual(ds.is_secret(name, value), want, name)

    def test_the_published_files_are_cleaned(self):
        self.write({'appsettings.json': '{"ConnectionStrings": {"Main": "Host=db;Password=hunter-zebra", "Lite": "Data Source=a.db"}, "N": [{"Token": "abc123"}]}',
                    'appsettings.Development.json': '{}', 'appsettings.Development.local.json': '{}', 'x.local.json': '{}', 'cert.pfx': 'x', '.env': 'A=1',
                    'App.exe': '', 'createdump.exe': '', 'App.runtimeconfig.json': '{}', 'wwwroot/site.json': '{}'})
        removed, blanked = ds.clean_output(self.root)
        self.assertEqual(sorted(removed), ['.env', 'appsettings.Development.json', 'appsettings.Development.local.json', 'cert.pfx', 'x.local.json'])
        self.assertEqual(blanked, {'ConnectionStrings__Main': 'Host=db;Password=hunter-zebra', 'N__0__Token': 'abc123'})
        with open(os.path.join(self.root, 'appsettings.json')) as fh:
            self.assertEqual(json.load(fh), {'ConnectionStrings': {'Lite': 'Data Source=a.db'}, 'N': [{}]})
        self.assertEqual(ds.entry_of(self.root, 'App.csproj'), 'App.exe')
        self.write({'My.Site App.exe': '', 'web.config': '<aspNetCore processPath=".\\My.Site App.exe" />'})
        self.assertEqual(ds.entry_of(self.root, 'App.csproj'), 'My.Site App.exe')

    def test_private_values_in_unusual_places(self):
        both = '{"Db": {"Password": 123456, "Host": "h"}}'
        self.write({'Config/appsettings.json': both, 'wwwroot/a.local.json': 'x', 'wwwroot/a.local.json.gz': 'x', 'wwwroot/a.css.gz': 'x',
                    'wwwroot/appsettings.Development.json': both, 'wwwroot/appsettings.Development.json.br': 'x', 'k.pem': 'BEGIN PRIVATE KEY', 'c.pem': 'CERT',
                    'local.settings.json': '{}', 'firebase.json': '{"private_key": "abc"}', 'data.json': '{"key": "title"}'})
        with open(os.path.join(self.root, 'appsettings.json'), 'w', encoding='utf-16') as fh:
            fh.write('{"Jwt": {"Key": "zebra-lion"}}')
        _removed, blanked = ds.clean_output(self.root)
        self.assertEqual(blanked, {'Jwt__Key': 'zebra-lion', 'Db__Password': '123456'})
        left = sorted(os.path.relpath(os.path.join(r, n), self.root).replace(os.sep, '/') for r, _d, f in os.walk(self.root) for n in f)
        self.assertEqual(left, ['Config/appsettings.json', 'appsettings.json', 'c.pem', 'data.json', 'firebase.json', 'wwwroot/a.css.gz',
                                'wwwroot/appsettings.Development.json'])
        self.assertEqual(ds.read_json(os.path.join(self.root, 'wwwroot', 'appsettings.Development.json')), {})
        self.assertEqual(ds.readable_secrets(self.root), ['firebase.json'])
        self.write({'appsettings.json': '{"Password": "x"'})
        with self.assertRaises(BuildError):
            ds.clean_output(self.root)

    def test_the_value_of_the_app_wins(self):
        self.write({'A.csproj': project(sdk=WEB), 'appsettings.json': '{"Db": "Server=localhost;Password=a", "Jwt": {"Key": "real"}}',
                    'appsettings.Production.json': '{"Db": "Server=prod;Password=b"}', 'appsettings.Development.json': '{"Jwt": {"Key": "mine"}}',
                    'Config/appsettings.json': '{"Mail": {"Pass": "c"}}'})
        found = ds.settings(self.root, 'A.csproj')
        self.assertEqual((found['values'], found['developer']), ({'Db': 'Server=prod;Password=b', 'Jwt__Key': 'real', 'Mail__Pass': 'c'}, set()))

    def test_the_app_decides_the_address(self):
        self.write({'appsettings.json': '{"Urls": "http://*:80", "Kestrel": {"Endpoints": {"A": {"Url": "https://*:443"}}, "Limits": {"X": 1}}, "Title": "x"}',
                    'wwwroot/.env': 'A=1'})
        self.assertEqual(ds.clean_output(self.root), ([os.path.join('wwwroot', '.env')], {}))
        with open(os.path.join(self.root, 'appsettings.json')) as fh:
            self.assertEqual(json.load(fh), {'Kestrel': {'Limits': {'X': 1}}, 'Title': 'x'})
        self.write({'Program.cs': 'app.Run("http://localhost:5000");'})
        self.assertFalse(ds.listens_in_code(self.root))
        self.write({'Program.cs': 'b.WebHost.ConfigureKestrel(o => o.ListenAnyIP(5000));'})
        self.assertTrue(ds.listens_in_code(self.root))


class Starting(Folder):
    def setUp(self):
        super().setUp()
        self.scope = {'__name__': 'launcher', '__file__': os.path.join(self.root, 'main.py')}
        exec(launcher.render_launcher({'mode': 'dotnet', 'build_id': '1', 'app_id': 'H2E-x'}), self.scope)
        self.scope['LANGUAGE'][0] = 'en'

    def test_an_update_keeps_what_was_changed(self):
        src, dst = os.path.join(self.root, 'src'), os.path.join(self.root, 'dst')
        self.write({'src/App.dll': 'one', 'src/appsettings.json': 'one', 'src/app.db': 'one', 'src/wwwroot/a.css': 'one', 'src/old.dll': 'one'})
        self.scope['_copy_site'](src, dst)
        self.write({'dst/app.db': 'mine', 'dst/wwwroot/uploads/p.png': 'photo', 'src/App.dll': 'two', 'src/app.db': 'two', 'src/wwwroot/a.css': 'two'})
        os.remove(os.path.join(src, 'old.dll'))
        self.scope['_copy_site'](src, dst)
        self.assertEqual(self.read('dst/App.dll'), 'one')            # same build: nothing is checked again
        self.scope['CONFIG']['build_id'] = '2'
        self.scope['_copy_site'](src, dst)
        self.assertEqual([self.read('dst/' + n) for n in ('App.dll', 'app.db', 'wwwroot/a.css', 'wwwroot/uploads/p.png')], ['two', 'mine', 'two', 'photo'])
        self.assertFalse(os.path.exists(os.path.join(dst, 'old.dll')))

    def test_an_update_never_replaces_a_database_with_open_rows(self):
        src, dst = os.path.join(self.root, 'src'), os.path.join(self.root, 'dst')
        self.write({'src/app.db': 'one', 'src/b.db': 'one'})
        self.scope['_copy_site'](src, dst)
        self.write({'dst/app.db-wal': 'rows', 'dst/b.db-wal': 'rows', 'src/app.db': 'two'})
        os.remove(os.path.join(src, 'b.db'))
        self.scope['CONFIG']['build_id'] = '2'
        self.scope['_copy_site'](src, dst)
        self.assertEqual((self.read('dst/app.db'), self.read('dst/b.db')), ('one', 'one'))

    def test_a_copy_that_was_interrupted_is_finished(self):
        src, dst = os.path.join(self.root, 'src'), os.path.join(self.root, 'dst')
        self.write({'src/a.css': 'one', 'src/b.css': 'one'})
        real = os.replace
        with mock.patch.object(os, 'replace', lambda a, b: (_ for _ in ()).throw(OSError('off')) if b.endswith('b.css') else real(a, b)):
            with self.assertRaises(OSError):
                self.scope['_copy_site'](src, dst)
        self.assertFalse(os.path.exists(os.path.join(dst, 'b.css')))
        self.scope['CONFIG']['build_id'] = '2'
        self.write({'src/a.css': 'two'})
        self.scope['_copy_site'](src, dst)
        self.assertEqual((self.read('dst/a.css'), self.read('dst/b.css')), ('two', 'one'))

    def test_a_php_app_of_an_older_builder_keeps_its_data(self):
        src, dst = os.path.join(self.root, 'src'), os.path.join(self.root, 'dst')
        self.write({'src/index.php': 'new', 'src/data/a.sqlite': 'new', 'src/storage/x.txt': 'new', 'dst/.h2e-build': '0', 'dst/index.php': 'old',
                    'dst/data/a.sqlite': 'mine', 'dst/storage/x.txt': 'mine'})
        self.scope['_copy_site'](src, dst, self.scope['PRESERVE'])
        self.assertEqual([self.read('dst/' + n) for n in ('index.php', 'data/a.sqlite', 'storage/x.txt')], ['new', 'mine', 'mine'])

    def test_settings_files_of_any_editor(self):
        self.scope['CONFIG']['user_env'] = True
        with open(os.path.join(self.root, '.env'), 'w', encoding='utf-16') as fh:
            fh.write('A=1\n=2\n')
        self.assertEqual(self.scope['_user_env'](self.root), {'A': '1'})

    def test_the_first_request(self):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', '/in' if self.path == '/' else 'http://127.0.0.1:1/')
                self.end_headers()

            def log_message(self, *_):
                pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.dict(os.environ, {'http_proxy': 'http://127.0.0.1:1'}):
            self.assertTrue(self.scope['answers'](f'http://127.0.0.1:{server.server_port}/'))
        self.assertEqual(self.scope['FIRST_ANSWER'], [302])

    def read(self, rel):
        with open(os.path.join(self.root, rel)) as fh:
            return fh.read()

    def test_the_reason_in_the_words_of_the_site(self):
        self.write({'log': 'earlier\nSystem.Old.OldException: no\ninfo: started\nUnhandled exception. System.InvalidOperationException: No connection string.\n   at X\n'})
        self.scope['SERVER_LOG'][:] = [os.path.join(self.root, 'log'), 30]
        self.assertEqual(self.scope['server_says'](), 'No connection string.')
        with open(self.scope['SERVER_LOG'][0], 'ab') as fh:      # SQL Server puts a bare Windows number inside the real reason
            fh.write(b'\nUnhandled exception. Microsoft.Data.SqlClient.SqlException (0x80131904): The server was not found.\n'
                     b' ---> System.ComponentModel.Win32Exception (0x89C50107): Unknown error (0x89c50107)\n')
        self.assertEqual(self.scope['server_says'](), 'The server was not found.')

    def test_the_setup_screen_asks_what_is_missing(self):
        s = self.scope
        s['CONFIG'].update(needs=['ConnectionStrings__App'], settings=['Mail__Host', 'Mail__Password'], servers=['PostgreSQL'], title='Shop')
        self.assertEqual(s['first_time']({}), ['ConnectionStrings__App'])
        self.assertEqual(s['first_time']({'connectionstrings__app': 'x'}), [])
        for reason, name in (('ConnectionStrings:App is not configured.', 'ConnectionStrings__App'), ("Connection string 'Main' not found.", 'ConnectionStrings__Main'),
                             ('28P01: password authentication failed for user "x"', 'ConnectionStrings__App')):
            fields = s['setup_fields']({'ConnectionStrings__App': 'Host=db;Database=d;Username=u;Password=hunter'}, reason)
            self.assertEqual([f['name'] for f in fields if f['required']], [name])
            self.assertNotIn('hunter', json.dumps(fields))
        self.assertEqual({f['name']: f['type'] for f in fields}, {'ConnectionStrings__App': 'db', 'Mail__Host': 'text', 'Mail__Password': 'secret'})

    def test_a_connection_without_a_password_can_be_changed(self):
        self.write({'A.csproj': project(sdk=WEB), 'appsettings.json': json.dumps({'ConnectionStrings': {
            'Main': 'Server=(localdb)\\X;Database=shop;Trusted_Connection=True;MultipleActiveResultSets=true', 'File': 'Data Source=app.db', 'Own': 'Server=a;Password=hunter22'}})})
        known = ds.settings(self.root, 'A.csproj')['connections']
        self.assertEqual(list(known), ['ConnectionStrings__Main'])
        s, page = self.scope, []
        s['CONFIG'].update(known=known, servers=['SQL Server'], title='Shop')
        s['app_data_dir'] = lambda: self.root
        s['CLOSED'].append(1)
        api = s['SetupApi']()
        s['ask_settings'](mock.Mock(load_html=page.append), api, 'The server was not found.', False)
        self.assertIn('"database": "shop"', page[0])
        text = s['make_connection']('SQL Server', {'host': 'db', 'database': 'shop', 'user': 'u', 'password': 'p'}, api._values['ConnectionStrings__Main'])
        self.assertEqual(text, 'Server=db;Database=shop;User ID=u;Password=p;MultipleActiveResultSets=true')

    def test_connection_texts(self):
        make, parts = self.scope['make_connection'], self.scope['connection_parts']
        given = {'host': 'db', 'port': '', 'database': 'd', 'user': 'u', 'password': 'a;b="c" '}
        for kind in ('PostgreSQL', 'SQL Server', 'MySQL'):
            text = make(kind, given, 'Server=old;Password=old;SSL Mode=Require')
            got = parts(text)
            self.assertEqual((got['host'], got['database'], got['user'], got['password']), ('db', 'd', 'u', 'a;b="c" '), text)
            self.assertIn('SSL Mode=Require', text)
            self.assertNotIn('old', text)
        self.assertEqual(make('SQL Server', {'host': 'PC\\X', 'port': '1500', 'database': 'd', 'trust': True}),
                         'Server=PC\\X,1500;Database=d;Integrated Security=True;TrustServerCertificate=True')
        self.assertEqual(parts('Server=tcp:a.b,1500;Database=d')['port'], '1500')
        self.assertEqual(self.scope['from_address']('postgres://u:p%3B1@h:6/d?sslmode=require'), 'Host=h;Port=6;Database=d;Username=u;Password="p;1";SSL Mode=Require')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_what_was_filled_in_is_kept_encrypted(self):
        s = self.scope
        s['CONFIG'].update(user_env=True, servers=['PostgreSQL'])
        self.write({'.env': '# Settings of Shop. One per line\nConnectionStrings__App=Host=a;Password=hunter\nOther=\n'})
        self.assertEqual(s['site_settings'](self.root)['ConnectionStrings__App'], 'Host=a;Password=hunter')     # moved out of the old text file
        with open(os.path.join(self.root, '.env')) as fh:
            self.assertNotIn('hunter', fh.read())
        with open(os.path.join(self.root, 'settings.bin'), 'rb') as fh:
            self.assertNotIn(b'hunter', fh.read())
        self.write({'.env': 'ConnectionStrings__App=admin\n'})                                                # a file of an administrator stays
        self.assertEqual(s['site_settings'](self.root)['ConnectionStrings__App'], 'admin')
        with open(os.path.join(self.root, '.env')) as fh:
            self.assertEqual(fh.read(), 'ConnectionStrings__App=admin\n')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_saving_on_the_setup_screen(self):
        s = self.scope
        s['app_data_dir'] = lambda: self.root
        api = s['SetupApi']()
        item = {'name': 'ConnectionStrings__App', 'kind': 'PostgreSQL', 'host': '127.0.0.1', 'port': '1', 'database': 'd', 'user': 'u', 'password': 'p', 'trust': False}
        self.assertIn('error', api.save(json.dumps([item])))         # pages of the site cannot use it
        api._open = True
        self.assertIn('server', api.save(json.dumps([{**item, 'host': ''}]))['error'])
        self.assertIn('server', api.save(json.dumps([{**dict.fromkeys(item, ''), 'name': item['name'], 'kind': 'PostgreSQL', 'required': True}]))['error'])
        self.assertTrue(api.save(json.dumps([item]))['anyway'])
        self.assertEqual(api.save(json.dumps([item]), True), {})
        self.assertEqual((api._answer, api._open), ('save', False))
        api._values, api._open = s['saved_settings'](self.root), True
        self.assertIn('another server', api.save(json.dumps([{**item, 'host': 'evil', 'password': ''}]), True)['error'])
        api.save(json.dumps([{**item, 'user': 'v', 'password': ''}]), True)
        self.assertEqual(s['saved_settings'](self.root), {'ConnectionStrings__App': 'Host=127.0.0.1;Port=1;Database=d;Username=v;Password=p'})

    def test_the_builder_finds_what_the_code_needs(self):
        self.write({'A/A.csproj': project(sdk=WEB, extra='<ItemGroup><ProjectReference Include="..\\B\\B.csproj" /></ItemGroup>'), 'B/B.csproj': project(),
                    'A/Program.cs': 'var a = c.GetConnectionString("Main"); c.GetConnectionString("Has");\n// c.GetConnectionString("Old")\n'
                                    'var k = Configuration["Mail:Host"] ?? throw new X(); var o = Configuration["Maybe"];',
                    'B/Db.cs': 'cfg.GetConnectionString("Other")', 'A/appsettings.json': '{"ConnectionStrings": {"Has": "Data Source=a.db", "Main": ""}}'})
        seen = registry.inspect_folder(os.path.join(self.root))['candidates'][0]
        self.assertEqual([n['name'] for n in seen['needs']], ['ConnectionStrings__Main', 'Mail__Host', 'ConnectionStrings__Other'])

    def test_a_database_on_this_pc_is_known(self):
        for text, local in (('Server=(localdb)\\MSSQLLocalDB;Database=a', True), ('Server=.\\SQLEXPRESS;Database=a', True), ('Data Source=localhost,1433', True),
                            ('Database=a;Host=127.0.0.1;Port=5432', True), ('Server=.;Database=a', True), ('Server=tcp:db.example.com,1433', False),
                            ('Host=localhost.example.com', False), ('Data Source=app.db', False)):
            self.assertEqual(bool(ds.ON_THIS_PC.search(text)), local, text)

    def test_its_words_reach_the_result(self):
        job = mock.Mock(redact=lambda text: text.replace('hunter', '***'))

        def answer(report, **more):
            def popen(cmd, **_):
                with open(cmd[1].split('=', 1)[1], 'w', encoding='utf-8') as fh:
                    json.dump(report, fh)
                return mock.Mock()
            with mock.patch.object(exe_build.subprocess, 'Popen', popen):
                return exe_build.self_test('x.exe', self.root, job, **more)
        got = answer({'results': [{'path': '/', 'status': 500}], 'serverSays': 'No connection string.'})
        self.assertIn('The site says: No connection string.', got['text'])
        self.assertIn('It says: Boom', answer({'startError': 'x', 'results': [], 'serverSays': 'Boom'})['broken'])
        away = {'startError': 'x', 'results': [], 'serverSays': 'The server was not found. Verify that SQL Server allows remote connections.'}
        self.assertIn('broken', answer(away))
        got = answer(away, servers=['SQL Server'])               # the app is fine, only its database is somewhere else
        self.assertNotIn('broken', got)
        self.assertIn('SQL Server database could not be reached', got['text'])
        self.assertIn('broken', answer({**away, 'serverSays': 'Object reference not set'}, servers=['SQL Server']))
        self.assertNotIn('hunter', str(answer({'results': [{'path': '/', 'status': 500}], 'serverSays': 'Cannot open Password=hunter'})))


if __name__ == '__main__':
    unittest.main()
