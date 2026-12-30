# Dictation on a mouse button

GNOME custom shortcuts do not accept mouse buttons, and Mutter hands clicks over
Wayland windows straight to the application, so neither the shortcut editor nor a
Shell extension can catch them. This small user service reads one mouse directly.

- With `--exclusive` applications do not get the button (a browser no longer goes
  Forward), except while such a process runs. Only that button is remapped, inside the
  kernel driver; stopping the service or reconnecting the mouse undoes it.
- Without `--exclusive` the button also keeps its normal action everywhere.
- It is ignored while a process given with `--unless-running` exists, focused or not.
  Recording is checked at the moment of the press; the button returns to applications
  within three seconds of the game starting.
- The udev rule opens only this mouse to the logged-in user, never a keyboard.

Gaming keyboards often expose a mouse node of their own (Razer DeathStalker V2 Pro,
`1532:0290`, does), so do not trust the name alone. `/proc/bus/input/devices` lists names,
ids and `eventN` nodes; `sudo head -c24 /dev/input/eventN | wc -c` prints 24 only once
that device moves. Set the USB id, button (`middle`, `back`, `forward`) and process names in
the `.service` file, and the same id in the `.rules`
and `.quirks` files (there also the button: `BTN_MIDDLE`, `BTN_SIDE` or `BTN_EXTRA`). libinput
reads the quirk at the next login. Then:

```bash
install -Dm755 hyprwhspr-mouse-button.py -t ~/.local/share/hyprwhspr/mouse-button/
install -Dm644 hyprwhspr-mouse-button.service -t ~/.config/systemd/user/
sudo install -m644 71-hyprwhspr-mouse.rules -t /etc/udev/rules.d/
sudo install -Dm644 local-overrides.quirks -t /etc/libinput/  # merge by hand if it exists
sudo udevadm control --reload
sudo udevadm trigger --action=change --subsystem-match=input
systemctl --user daemon-reload
systemctl --user enable --now hyprwhspr-mouse-button
journalctl --user -u hyprwhspr-mouse-button -f
```

To remove it, disable the service, delete the script, unit and rule, remove the
`[hyprwhspr dictation mouse]` section from `/etc/libinput/local-overrides.quirks`, and reload both managers.
