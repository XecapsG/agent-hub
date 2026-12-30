# Keep picture files with the database

New reports, questions and inline chat pictures use private files in `data/objects`.
Each file name is the SHA-256 of the original bytes. A preview has its own sum.
Equal bytes use the same file. SQLite keeps the names, positions and access rules.
In the picture columns, a BLOB holds old bytes and TEXT holds a checksum.
Old and new rows work together. Regular chat uploads stay in `data/uploads`.
On Windows without WSL the database keeps the pictures itself. Nothing below is needed there.

## Rollout and optional move

1. Keep a verified private backup on a separate disk, including the last complete
   daily database and its files. Keep a copy outside normal rotation.
   Use a private Linux file system with hard links and directory sync.
2. Update the page server, chats, command line and disk job together before new
   writes. Older builds cannot read checksum rows. A chat that still runs an
   older program gets its pictures as BLOB until its next start. For rollback keep a build
   with this reader. A restore from before the upgrade loses later changes.
3. Moving old rows is optional. Only the host runs it, with owner approval for
   the database change. Stop all Hub writers and backup jobs first. Leave room
   for three times the database size plus 64 MiB. From the Hub root run
   `python3 -B -m hub.move_pictures` for a read-only count and check.
4. To move, run `python3 -B -m hub.move_pictures --move`. It checks the database
   and existing sums, writes and syncs files, checks them again and commits all
   references together. SQLite then repacks the database to omit free pages.
   Nothing runs this command on startup or during backup.
5. After an interruption keep the database, journal and both object folders.
   With writers still off, repeat the authorized move. SQLite recovers its
   transaction. Complete files can be reused. Unfinished or unused files stay
   private. On damage or a bad sum, stop and check the independent copy.
6. Check again without `--move`. Expect zero inline values. Check originals,
   previews and pending chat pictures before resuming work. Today's existing
   backup stays unchanged. Test a restore of the next complete day.

## Recovery

Keep `data/backups/objects` with the local daily databases. All seven days
share links to the same bytes. A link protects against a missing name.
Damage to the bytes affects every link. Never edit these files in place.
The second disk holds an independent copy of just the pictures named by
its daily database under `data/objects`, shared between days on that disk.
Keep the usual holds, exclusions and retention rules.

For a restore to an empty folder put the selected database at `data/hub.sqlite3`
and the matching objects beside it at `data/objects`. A second-disk restore
already puts the pictures there. From local backups on the same disk, only
when the destination is absent, use `cp -al data/backups/objects data/objects`.
Keep folders mode 700 and files 600. With writers off check the restored data
with `python3 -B -m hub.move_pictures` before starting. Old copies can still
have inline values. Keep all original folders and recovery evidence.
