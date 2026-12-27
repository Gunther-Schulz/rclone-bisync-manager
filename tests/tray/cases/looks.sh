sed -i 's/^    remote: photos/&\n    active: true/; s/  photos:/  my_photos \& more:/' $CFG
tray; sleep 4; rbm add-sync "my_photos & more" papers; sleep 4; rm $D/local/photos/photos-[1-7].txt; mv $D/local/papers /tmp/t/away; rbm add-sync "my_photos & more" papers; sleep 3; closemenu; shot light; openmenu; shot lightmenu; closemenu; menu | head -4
say "dark, while it runs"; gsettings set org.gnome.desktop.interface color-scheme prefer-dark; sleep 1.5; shot dark; win click "my_photos/Delete them"; sleep 2; shot darkask; key Escape
say "large text"; gsettings set org.gnome.desktop.interface text-scaling-factor 1.4; sleep 1.5; shot text; windows; tail -3 /tmp/t/tray.log
