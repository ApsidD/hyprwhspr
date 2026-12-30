# Dictation on a mouse button

GNOME custom shortcuts do not accept mouse buttons, and Mutter hands clicks over
Wayland windows straight to the application, so neither the shortcut editor nor a
Shell extension can catch them. This small user service reads one mouse directly.

- The button keeps its normal action in applications (Forward in a browser).
- It is ignored while a process given with `--unless-running` exists, focused or not.
  The check happens at the moment of the press.
- The udev rule opens only this mouse to the logged-in user, never a keyboard.

Gaming keyboards often expose a mouse node of their own (Razer DeathStalker V2 Pro,
`1532:0290`, does), so do not trust the name alone. `/proc/bus/input/devices` lists names,
ids and `eventN` nodes; `sudo head -c24 /dev/input/eventN | wc -c` prints 24 only once
that device moves. Set the USB id, button (`middle`, `back`, `forward`) and process names in
the `.service` file, and the same id in the `.rules` file. Then:

```bash
install -Dm755 hyprwhspr-mouse-button.py -t ~/.local/share/hyprwhspr/mouse-button/
install -Dm644 hyprwhspr-mouse-button.service -t ~/.config/systemd/user/
sudo install -m644 71-hyprwhspr-mouse.rules -t /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --action=change --subsystem-match=input
systemctl --user daemon-reload
systemctl --user enable --now hyprwhspr-mouse-button
journalctl --user -u hyprwhspr-mouse-button -f
```

To remove it, disable the service, delete these three files and reload both managers.
