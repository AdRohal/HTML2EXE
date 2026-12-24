"""What a finished app says to the person who uses it. This is the original; every other language has the same names.

{app}, {host} and other words in braces are filled in by the app and stay as they are.
"""
NAME = 'English'
WORDS = {
    # while the app starts
    'starting': 'Starting…',
    'starting_slow': 'The first start can take a few minutes.',

    # the setup screen, first start: a title, a sentence below it, and a small link to go on without filling in anything
    'setup_title': 'Set up {app}',
    'setup_lead': 'A few details are needed before the first start. You only do this once. Ask the person who gave you this app if you do not know them.',
    'setup_skip': 'Skip for now',
    # the same screen, opened later from the Start menu
    'settings_title': 'Settings of {app}',
    'settings_lead': 'Change what you need. The app then starts with it.',
    'settings_skip': 'Open without changes',
    # the same screen, when something is wrong
    'attention_title': '{app} needs your attention',
    'failed_title': '{app} could not start',
    'app_says': 'The app says: {text}',
    'first_page_error': 'Its first page shows an error.',
    'check_lead': 'Check these settings. The app then starts again by itself.',
    'retry_lead': 'Try again. If it keeps happening, send the technical log to the person who gave you this app.',
    'open_anyway': 'Open the app anyway',

    # labels of the fields (short)
    'language': 'Language',
    'database': 'Database',
    'database_of': 'Database: {name}',
    'type': 'Type',                                          # the type of database: PostgreSQL, MySQL...
    'server': 'Server',
    'port': 'Port',                                          # the network port, a number
    'database_name': 'Database name',
    'user_name': 'User name',
    'password': 'Password',
    'connection_text': 'Connection text',                    # a "connection string": one line with server, name and password in it
    'connection_text_of': 'Connection text: {name}',
    'server_example': 'for example db.company.com',
    'saved_hint': 'Saved',                # gray text inside an empty password field, must be short
    'trust': 'Trust the server’s own certificate. Only for a server inside your company.',
    'other_settings': 'Other settings',

    # buttons and links
    'show': 'Show',                                          # shows the typed password, must be short
    'hide': 'Hide',
    'show_field': 'Show: {field}',                           # read aloud for blind people, {field} is a label such as Password
    'use_text': 'I have one connection text to paste',
    'use_fields': 'Fill in the fields instead',
    'save_open': 'Save and open',
    'save_anyway': 'Save anyway',
    'checking': 'Checking…',
    'try_again': 'Try again',
    'technical_log': 'Open the technical log',
    'encrypted_note': 'Saved encrypted on this PC, for your Windows account only.',

    # what is wrong with the typed values
    'err_save': 'The settings could not be saved. Try again.',
    'err_paste': 'Paste the connection text first.',
    'err_port': 'The port is a number, such as {number}.',
    'err_server': 'Fill in the server.',
    'err_database': 'Fill in the database name.',
    'err_user': 'Fill in the user name.',
    'err_field': 'Fill in this field: {field}',
    'err_password_again': 'This is another server, so type the password again.',
    'err_no_answer': 'No answer from {host} on port {port}. Check the server name, the port and your internet connection.',

    # Windows message boxes
    'could_not_start': 'The app could not start.',
    'server_ended': 'Its server ended with code {code}.',    # "server" is here the hidden part of the app itself
    'server_silent': 'Its server did not answer.',
    'details': 'Details: {path}',
    'protected_settings': 'The protected settings of the app could not be read ({reason}).',
    'files_not_ready': 'The files of the app could not be prepared ({reason}). Is it open already?',
    'webview2': '{app} needs the Microsoft Edge WebView2 Runtime, which is not installed on this PC.\n\n'
                'Open the download page now? (It is free and takes about a minute.)',
}
