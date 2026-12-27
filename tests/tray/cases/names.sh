python3 - <<P
import yaml, os
c=yaml.safe_load(open("$CFG")); L="$D/local/"; C="$D/cloud/"
long="Bilder_vom_Gemäldekatalog_mit_einem_sehr_langen_Namen_ohne_Leerzeichen_Übersicht_2026"
names={"Fotoalbum Österreich, Schweiz und Südtirol im Sommer (Großformat)":"Fotos/Reisen/Österreich, Schweiz und Südtirol im Sommer/Großformat unbearbeitet", long:long, "Müll & Söhne <b>":"Müll", "日本語":"日本語"}
c["sync_jobs"]={k:dict(local=v,rclone_remote="cloud",remote=v,schedule="0 6 * * *") for k,v in names.items()}
for v in names.values():
    os.makedirs(L+v); os.makedirs(C+v)
    for i in range(8): open(f"{L}{v}/Straße {i} und ein recht langer Dateiname, wie ihn die Kamera vergibt.txt","w").write(str(i))
yaml.safe_dump(c,open("$CFG","w"),allow_unicode=True)
P
tray; sleep 5; win click "Sync all"; sleep 7; win | grep -v button | head -20; closemenu
for f in "$D"/local/*/; do rm "$f"/*[1-7]\ und* 2>/dev/null; done; mv "$D/local/Fotos" /tmp/t/away; win click "Sync all"; sleep 7; closemenu; shot long; openmenu; shot longmenu; closemenu
win click "Bilder/Delete them"; sleep 2; shot longask; key Escape; win click Program; sleep .5; shot longprogram; win click "Copy details"; sleep .4; shot copied
