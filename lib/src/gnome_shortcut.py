"""Edit an existing GNOME custom shortcut for toggling hyprwhspr recording."""

import os
import subprocess
import sys
from pathlib import Path

try:
    from .service_log import log
except ImportError:
    from service_log import log


MEDIA_KEYS = 'org.gnome.settings-daemon.plugins.media-keys'
CUSTOM_KEY = f'{MEDIA_KEYS}.custom-keybinding'
CUSTOM_PATH = '/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/'
SYSTEM_SHORTCUT_SCHEMAS = (
    'org.gnome.desktop.wm.keybindings',
    'org.gnome.mutter.keybindings',
    'org.gnome.mutter.wayland.keybindings',
    'org.gnome.shell.keybindings',
    MEDIA_KEYS,
)
ABOVE_TAB_KEYCODE = 0x29 + 8  # KEY_GRAVE plus the XKB keycode offset


def _custom_shortcuts():
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return []
    media_schema = source.lookup(MEDIA_KEYS, True)
    custom_schema = source.lookup(CUSTOM_KEY, True)
    if media_schema is None or custom_schema is None:
        return []
    media_keys = Gio.Settings.new_full(media_schema, None, None)
    return [
        Gio.Settings.new_full(custom_schema, None, path)
        for path in media_keys.get_strv('custom-keybindings')
        if path.startswith(CUSTOM_PATH) and path.endswith('/') and '//' not in path
    ]


def _toggle_shortcut(shortcuts):
    from gi.repository import GLib

    matches = []
    for shortcut in shortcuts:
        try:
            _, argv = GLib.shell_parse_argv(shortcut.get_string('command'))
        except GLib.Error:
            continue
        if len(argv) == 3 and Path(argv[0]).name == 'hyprwhspr' and argv[1:] == ['record', 'toggle']:
            matches.append(shortcut)
    return matches[0] if len(matches) == 1 else None


def can_edit_shortcut():
    if 'gnome' not in os.environ.get('XDG_CURRENT_DESKTOP', '').lower().split(':'):
        return False
    try:
        import gi
        gi.require_version('Gio', '2.0')
        gi.require_version('Gtk', '4.0')
    except (ImportError, ValueError):
        return False
    try:
        shortcut = _toggle_shortcut(_custom_shortcuts())
        return shortcut is not None and shortcut.is_writable('binding')
    except Exception as exc:
        # GNOME settings are optional. A failed lookup must not disable the tray.
        log(f"[TRAY] Could not read GNOME keyboard shortcuts: {exc}")
        return False


def open_editor():
    # The tray owns its own GLib context. GTK needs a separate main thread.
    subprocess.run([sys.executable, str(Path(__file__).resolve())], check=True)


def _enabled_extension_schemas():
    from gi.repository import Gio, GLib

    interface = 'org.gnome.Shell.Extensions'
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    reply = bus.call_sync(interface, '/org/gnome/Shell/Extensions', interface,
                          'ListExtensions', None, GLib.VariantType.new('(a{sa{sv}})'),
                          Gio.DBusCallFlags.NONE, 750, None)
    for extension in reply.unpack()[0].values():
        schema_id = extension.get('settings-schema', '')
        if (extension.get('state') == 1 and isinstance(schema_id, str)
                and schema_id.startswith('org.gnome.shell.extensions.')):
            yield schema_id


def _system_bindings():
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return
    for schema_id in dict.fromkeys((*SYSTEM_SHORTCUT_SCHEMAS, *_enabled_extension_schemas())):
        schema = source.lookup(schema_id, True)
        if schema is None or schema.get_path() is None:
            continue
        settings = Gio.Settings.new_full(schema, None, None)
        for key in schema.list_keys():
            if key == 'custom-keybindings':
                continue
            value = settings.get_value(key)
            if value.get_type_string() == 'as':
                yield from value.unpack()
            elif value.get_type_string() == 's':
                yield value.unpack()


def _normalized_keyval(display, keyval, keycode, state, modifiers, group):
    from gi.repository import Gdk

    # GNOME represents the top number row with digits on AZERTY as well as US.
    unmodified = state & ~modifiers & ~Gdk.ModifierType.LOCK_MASK
    translated, base_key, *_ = display.translate_key(keycode, unmodified, group)
    if translated:
        keyval = base_key
    translated, shifted_key, *_ = display.translate_key(
        keycode, unmodified | Gdk.ModifierType.SHIFT_MASK, group)
    if translated and Gdk.KEY_0 <= shifted_key <= Gdk.KEY_9:
        keyval = shifted_key
    if keyval == Gdk.KEY_ISO_Left_Tab:
        keyval = Gdk.KEY_Tab
    return Gdk.keyval_to_lower(keyval)


def _candidate(keyval, modifiers):
    from gi.repository import Gdk, Gtk

    # Require Ctrl, Alt or Super for keys ordinarily used while typing.
    command_modifiers = (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
                         | Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK
                         | Gdk.ModifierType.HYPER_MASK)
    if not modifiers & command_modifiers and not Gdk.KEY_F1 <= keyval <= Gdk.KEY_F35:
        return None
    if not Gtk.accelerator_valid(keyval, modifiers) and keyval != Gdk.KEY_Tab:
        return None
    return Gtk.accelerator_name(keyval, modifiers)


def _same_accelerator(binding, candidate):
    from gi.repository import Gtk

    bindings = [binding]
    if binding.endswith('Above_Tab'):
        from gi.repository import Gdk

        mapped, _, keyvals = Gdk.Display.get_default().map_keycode(ABOVE_TAB_KEYCODE)
        if mapped:
            prefix = binding.removesuffix('Above_Tab')
            names = {Gdk.keyval_name(keyval) for keyval in keyvals if keyval}
            bindings = [prefix + name for name in names if name]
    for binding in bindings:
        valid, keyval, modifiers = Gtk.accelerator_parse(binding)
        if valid and Gtk.accelerator_name(keyval, modifiers) == candidate:
            return True
    return False


def _save_shortcut(path, old_binding, new_binding):
    from gi.repository import Gio, GLib

    try:
        occupied = any(_same_accelerator(binding, new_binding) for binding in _system_bindings())
    except GLib.Error as exc:
        log(f"[TRAY] Could not check GNOME keyboard shortcuts: {exc}")
        return 'Could not check GNOME shortcuts. Try saving again.'
    if occupied:
        return 'Already used by a GNOME system action. Choose a different shortcut.'
    shortcuts = _custom_shortcuts()
    for other in shortcuts:
        if other.get_property('path') != path and _same_accelerator(other.get_string('binding'), new_binding):
            return f'Already used by {other.get_string("name")}. Choose a different shortcut.'
    # Recheck before writing. GSettings uses the same last-writer behavior here as in GNOME Settings.
    shortcut = _toggle_shortcut(shortcuts)
    if (shortcut is None or shortcut.get_property('path') != path
            or shortcut.get_string('binding') != old_binding):
        return 'The shortcut changed in GNOME Settings. Close this window and try again.'
    if not shortcut.set_string('binding', new_binding):
        return 'GNOME could not save the shortcut.'
    Gio.Settings.sync()
    if shortcut.get_string('binding') != new_binding:
        return 'GNOME could not save the shortcut.'
    return None


def _show_editor(app):
    from gi.repository import Gdk, Gtk

    if app.get_active_window() is not None:
        app.get_active_window().present()
        return

    shortcut = _toggle_shortcut(_custom_shortcuts())
    window = Gtk.ApplicationWindow(application=app, title='hyprwhspr Keyboard Shortcut',
                                   default_width=420, resizable=False)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_top=20, margin_bottom=20, margin_start=20, margin_end=20)
    window.set_child(content)
    prompt = Gtk.Label(wrap=True, xalign=0)
    content.append(prompt)
    if shortcut is None:
        prompt.set_label('The dictation shortcut could not be found in GNOME Settings.')
        window.present()
        return

    old_binding = shortcut.get_string('binding')
    valid, keyval, modifiers = Gtk.accelerator_parse(old_binding)
    current = Gtk.accelerator_get_label(keyval, modifiers) if valid and keyval else 'None'
    prompt.set_label(f'Current shortcut: {current}\nPress a new key combination or a function key.')
    selection = Gtk.Label(label='Waiting for a shortcut…', xalign=0)
    content.append(selection)
    error = Gtk.Label(wrap=True, xalign=0)
    error.add_css_class('error')
    content.append(error)

    buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
    content.append(buttons)
    cancel = Gtk.Button(label='Cancel')
    cancel.connect('clicked', lambda _: window.close())
    buttons.append(cancel)
    save = Gtk.Button(label='Save', sensitive=False)
    save.add_css_class('suggested-action')
    buttons.append(save)

    pending = None

    def capture(controller, keyval, keycode, state):
        nonlocal pending
        modifiers = state & Gtk.accelerator_get_default_mod_mask()
        if keyval == Gdk.KEY_Escape and not modifiers:
            window.close()
            return True
        if controller.get_current_event().is_modifier():
            return True
        keyval = _normalized_keyval(window.get_display(), keyval, keycode, state,
                                    modifiers, controller.get_group())
        candidate = _candidate(keyval, modifiers)
        if candidate is None:
            if keyval not in (Gdk.KEY_Tab, Gdk.KEY_Return, Gdk.KEY_space):
                error.set_label('Use a function key or a combination with Ctrl, Alt or Super.')
                return True
            return False  # Keep keyboard navigation and button activation available.
        pending = candidate
        _, keyval, modifiers = Gtk.accelerator_parse(candidate)
        selection.set_label(Gtk.accelerator_get_label(keyval, modifiers))
        error.set_label('')
        save.set_sensitive(True)
        return True

    def apply(_):
        message = _save_shortcut(shortcut.get_property('path'), old_binding, pending)
        if message is None:
            window.close()
        else:
            error.set_label(message)

    save.connect('clicked', apply)
    controller = Gtk.EventControllerKey()
    controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    controller.connect('key-pressed', capture)
    window.add_controller(controller)
    window.connect('map', lambda widget: widget.get_surface().inhibit_system_shortcuts(None))
    window.connect('unmap', lambda widget: widget.get_surface().restore_system_shortcuts())
    window.present()


def main():
    import gi
    gi.require_version('Gio', '2.0')
    gi.require_version('Gdk', '4.0')
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gdk, Gtk

    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        log('[TRAY] Could not open the keyboard shortcut editor: no graphical display')
        return 1
    app = Gtk.Application(application_id='io.github.hyprwhspr.KeyboardShortcut')
    app.connect('activate', _show_editor)
    return app.run()


if __name__ == '__main__':
    raise SystemExit(main())
