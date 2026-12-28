# no settings yet, two folders at home and a cloud: for a reader who is to add a folder from the example config alone
rm -rf /tmp/t/home/.config/rclone-bisync-manager; mkdir -p ~/Documents/Letters ~/Pictures/Trip $D/cloud/Office/Letters
for i in 1 2 3 4 5; do echo "letter $i" > ~/Documents/Letters/letter-$i.txt; echo "picture $i" > ~/Pictures/Trip/trip-$i.jpg; done
echo "from a colleague" > $D/cloud/Office/Letters/letter-from-office.txt; tray; sleep 5; closemenu
