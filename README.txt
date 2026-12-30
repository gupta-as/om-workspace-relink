OM RELINK
Reconnects moved or renamed ORFs to their edits in OM Workspace
===============================================================

UNOFFICIAL. This tool is not made or endorsed by OM Digital Solutions or
Olympus. It changes OM Workspace's own database in a way OM does not document.
It makes a backup first and can undo every change, but you use it at your own
risk, without any warranty.

How far it has been tested: on ONE Windows PC, with one person's library of
about 2,000 edited ORFs (OM-1 and E-M1 Mark II) and OM's database version
1201, in December 2026. About 380 photos were reconnected there. Your setup
may differ. That is why the tool starts with a single trial photo.


THE PROBLEM IT SOLVES
OM Workspace remembers each photo's edits by the photo's exact location and
name. If you move or rename an ORF outside OM, your edits seem to vanish. They
are still in OM's database; OM just can't find the photo.

This tool finds the photo again by the capture time inside the ORF, and
corrects the location in OM's database. Your edits then reappear in OM's Edit
panel, as you left them.

It never changes your photos or their XMP files, and it sends nothing over the
internet.


WHAT YOU NEED
- Windows. It does not run on a Mac.
- Python 3.8 or later, free from https://www.python.org/downloads/
- The two files om_relink.py and README.txt in a folder of their own, not in
  your photo folders.


FIRST TIME
1. Make your own copy of OM's database folder, DB0100\database. OM shows where
   its database is under Tools > Options > Basic.
2. Close OM Workspace.
3. Open Command Prompt or PowerShell, go to the tool's folder, and start it:

      cd "C:\path\to\the\tool"
      py om_relink.py

   If "py" is not recognised, try "python" instead.
4. Answer the setup questions: where OM's database is, and where you keep
   photos after moving them.
5. Choose 1 (Check). It changes nothing.
6. Choose 2 (Reconnect). The first time, it reconnects only ONE photo.
7. Open OM and look at that photo. Are your settings in the Edit panel? Don't
   go by the thumbnail alone, because it can be an old copy.
8. Close OM and choose 2 again. If you say the trial worked, it reconnects the
   rest. If it didn't, choose 4 (Undo) and don't use the tool.


AFTER THAT
Whenever you have moved or renamed photos:
1. Close OM. Don't open the new folder in OM yet.
2. Start the tool, choose 1 (Check), then 2 (Reconnect).


WHAT THE RESULTS MEAN
Can reconnect       One clear match. Reconnect fixes these.
Two sets of edits   OM has more than one set of edits for the photo.
                    Use 3 (Choose) to pick one.
Unclear             Several photos were taken in the same second. The tool
                    won't guess. They are listed in the report.
Not found           OM has edits, but no matching ORF is in the folder.
                    Normal for photos you deleted.

Every run writes a list to the "reports" folder. It opens in Excel.


CHOOSING BETWEEN TWO SETS (menu 3)
For each photo you see the sets and their size in bytes. A much larger set
usually means more settings were changed. A few bytes' difference means
nothing. If you can't tell, keep what OM shows now.

   a number   use that set
   Enter      skip this photo for now
   f          use the largest set, for all the rest of this kind
   k          keep what OM shows now, for all the rest of this kind
   q          stop here, and go on to saving

Nothing is saved until you type YES at the end.

NOT YET CONFIRMED IN OM: replacing a set that OM shows now with an older one,
or giving old edits to a photo that OM has already opened at its new location.
Both worked in simulation only. Do one photo first and look at it in OM.


UNDO (menu 4)
Reverses the last Reconnect or Choose, all of it. Run it again to go back one
more step. Edits you made in OM since then are not affected.


LIMITS
- Only ORF files.
- Don't let any program write new capture times into the ORF itself. In
  Lightroom Classic, keep this setting OFF:
     Catalog Settings > Metadata >
     Write Date Or Time Changes Into Proprietary Raw Files
  Changing the time in Lightroom is fine while that setting is off.
- If you deleted an edited shot but kept another from the same second that OM
  has never seen, the kept one can get the deleted one's edits. If a photo
  looks wrong after a run, find it in the report, or use Undo.
- Photos with no capture time can't be matched.
- Two cameras of the same model that took photos in the same second can't be
  told apart.
- Folder or file names with accented or non-English letters are skipped,
  unless OM's database already shows how it stores such names.
- Network paths that start with \\ have not been tested. Mapped drive letters
  have.


IF A PHOTO WAS NOT FOUND
To save time, the tool opens only ORFs dated within one day of a missing
photo, going by the filename. ORFs with no date in the name are opened too,
unless their folder names a different year. If a photo should have been found,
choose 7 (Thorough check), which opens everything. To reconnect what it finds:
      py om_relink.py --apply --all


ALL COMMANDS
      py om_relink.py                    menu
      py om_relink.py --check            see what can be reconnected
      py om_relink.py --apply            reconnect
      py om_relink.py --choose           pick between two sets of edits
      py om_relink.py --undo             reverse the last change
   Add to check, apply or choose:
      --archive                          look in the archive folder
      --folder "PATH"                    look in PATH
      --all                              open every ORF


BACKUPS, AND RESTORING ONE BY HAND
Before every change, OM's database is copied to the "backups" folder. The
newest 20 are kept. Undo is the easy way back. If OM ever misbehaves:

1. Close OM Workspace.
2. In OM's DB0100\database folder, rename FileBasic.db to FileBasic_bad.db
3. Copy a FileBasic_(date)_(time).db from "backups" into that folder.
4. Rename the copy to FileBasic.db
5. Open OM. Any edits made since that backup will be missing.


AFTER AN OM UPDATE
If an update changes OM's database version or layout, the tool stops without
changing anything. The same happens if your OM uses a different version from
the one tested.

If it only says the version number is different, and you accept the risk:
1. Copy FileBasic.db somewhere safe.
2. In om_relink_settings.ini, set om_database_version to the new number.
3. Delete om_relink_trial.json, so the tool does its one-photo trial again.
4. Follow FIRST TIME from step 5. If the check still stops, the layout has
   changed. Put the old number back and don't use the tool.


MESSAGES
Anything starting with "STOPPED, nothing changed" is a safety stop.

close OM Workspace first      OM is still running.
the database is in use        Close OM, wait a few seconds, try again.
database is locked            Same as above.
folder not found              Is the drive connected?
database not found            Check om_relink_settings.ini.
drive ... has serial ...      The drive letter now belongs to a different
                              disk than the one OM knew. This tool can't
                              handle that safely.
record ... has changed        OM changed it meanwhile. Run Check again.


FILES THE TOOL CREATES
om_relink_settings.ini        your folders. Delete it to run setup again.
om_relink_trial.json          whether the trial photo worked
om_relink_choices.json        sets of edits you chose not to use
backups                       database copies, and what Undo needs
reports                       a list from every run

These contain your folder and file names, and the backups contain your edits.
Don't pass them on. Share only om_relink.py and README.txt.


HOW IT WORKS, FOR THE CURIOUS
OM's database is SQLite. file_table holds each photo's location: file_path,
file_name, disk_vsn (the drive's volume serial number) and path_key, which is
the path in capitals, an underscore, and that serial number in hexadecimal.
The edits are in meta_table.filter_data, linked by file_id. The tool changes
only those four location columns, in one transaction, and only while the
database is locked.
