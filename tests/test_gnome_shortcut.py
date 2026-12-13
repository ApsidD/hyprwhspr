"""GNOME shortcut discovery and saving without touching the desktop."""

import os
import shlex
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib' / 'src'))

import gnome_shortcut


class GnomeShortcutTests(unittest.TestCase):
    def setUp(self):
        self.shortcut = self.setting('/dictation/', '"/some path/hyprwhspr" record toggle', 'F6')
        self.other = self.setting('/other/', 'other-app', 'F7')
        self.shortcuts = [self.shortcut, self.other]
        self.enterContext(patch.object(gnome_shortcut, '_custom_shortcuts',
                                       return_value=self.shortcuts))
        self.enterContext(patch.object(gnome_shortcut, '_system_bindings',
                                       return_value=['<Alt>F4']))
        self.gio = Mock()
        repository = types.SimpleNamespace(
            GLib=types.SimpleNamespace(Error=ValueError,
                                       shell_parse_argv=lambda command: (True, shlex.split(command))),
            Gtk=types.SimpleNamespace(accelerator_parse=lambda binding: (True, binding, 0),
                                      accelerator_name=lambda keyval, _: keyval),
            Gdk=types.SimpleNamespace(
                Display=types.SimpleNamespace(get_default=lambda: types.SimpleNamespace(
                    map_keycode=lambda _: (True, [], [1, 2]))),
                keyval_name={1: 'grave', 2: 'asciitilde'}.__getitem__,
            ),
            Gio=self.gio,
        )
        self.enterContext(patch.dict(sys.modules, {'gi.repository': repository}))

    @staticmethod
    def setting(path, command, binding):
        values = {'command': command, 'binding': binding, 'name': 'Other application'}
        setting = Mock()
        setting.get_property.return_value = path
        setting.get_string.side_effect = values.__getitem__

        def set_string(key, value):
            values[key] = value
            return True

        setting.set_string.side_effect = set_string
        return setting

    def test_save_updates_only_the_existing_dictation_binding(self):
        self.assertIsNone(gnome_shortcut._save_shortcut('/dictation/', 'F6', 'F8'))
        self.shortcut.set_string.assert_called_once_with('binding', 'F8')
        self.other.set_string.assert_not_called()
        self.gio.Settings.sync.assert_called_once_with()

    def test_conflict_and_external_edit_leave_settings_untouched(self):
        self.assertIn('Other application', gnome_shortcut._save_shortcut('/dictation/', 'F6', 'F7'))
        self.assertIn('changed', gnome_shortcut._save_shortcut('/dictation/', 'F5', 'F8'))
        self.shortcut.set_string.assert_not_called()
        self.other.set_string.assert_not_called()

    def test_system_shortcut_conflict_leaves_settings_untouched(self):
        self.assertIn('GNOME system action',
                      gnome_shortcut._save_shortcut('/dictation/', 'F6', '<Alt>F4'))
        self.shortcut.set_string.assert_not_called()

    def test_failed_system_shortcut_check_leaves_settings_untouched(self):
        with patch.object(gnome_shortcut, '_system_bindings', side_effect=ValueError('timed out')):
            self.assertIn('Could not check',
                          gnome_shortcut._save_shortcut('/dictation/', 'F6', 'F8'))
        self.shortcut.set_string.assert_not_called()

    def test_mutter_above_tab_alias_matches_the_current_layout(self):
        self.assertTrue(gnome_shortcut._same_accelerator('<Super>Above_Tab', '<Super>grave'))
        self.assertTrue(gnome_shortcut._same_accelerator('<Super>Above_Tab', '<Super>asciitilde'))
        self.assertFalse(gnome_shortcut._same_accelerator('<Alt>Above_Tab', '<Super>grave'))

    def test_ambiguous_dictation_shortcuts_are_not_edited(self):
        self.shortcuts.append(self.setting('/duplicate/', 'hyprwhspr record toggle', 'F9'))
        self.assertIsNone(gnome_shortcut._toggle_shortcut(self.shortcuts))

    def test_other_recording_actions_are_not_selected(self):
        self.shortcuts[:] = [self.setting('/stop/', 'hyprwhspr record stop', 'F9')]
        self.assertIsNone(gnome_shortcut._toggle_shortcut(self.shortcuts))

    def test_rejected_write_is_reported(self):
        self.shortcut.set_string.side_effect = None
        self.shortcut.set_string.return_value = False
        self.assertIn('could not save', gnome_shortcut._save_shortcut('/dictation/', 'F6', 'F8'))
        self.gio.Settings.sync.assert_not_called()

    def test_write_that_does_not_persist_is_reported(self):
        self.shortcut.set_string.side_effect = None
        self.shortcut.set_string.return_value = True
        self.assertIn('could not save', gnome_shortcut._save_shortcut('/dictation/', 'F6', 'F8'))
        self.gio.Settings.sync.assert_called_once_with()

    def test_failed_settings_probe_disables_only_the_editor(self):
        with patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'ubuntu:GNOME'}), \
             patch.dict(sys.modules, {'gi': types.SimpleNamespace(require_version=Mock())}), \
             patch.object(gnome_shortcut, '_custom_shortcuts', side_effect=RuntimeError('dconf unavailable')), \
             patch.object(gnome_shortcut, 'log') as log:
            self.assertFalse(gnome_shortcut.can_edit_shortcut())
        log.assert_called_once()
