# Connected library

The connected library lets two of your computers search each other's saved
text, and lets one phone read it. It is off until you turn it on. Each computer
that turns it on can pair with one other computer and one phone. The phone is
read only.

The reader runs on your computer and listens only on its loopback address.
Tailscale Serve gives your paired devices an HTTPS route to the reader on your
private network. You control the Tailscale settings.

## Before you start

- Install Tailscale on each computer and on the phone, and sign in to the same
  Tailscale network on all of them.
- Tailscale Serve needs MagicDNS and HTTPS certificates. Check the computer's
  name before requesting a certificate. A public log permanently records its
  full Tailscale name, such as `computer.network.ts.net`. Access to the reader
  stays private. [Tailscale explains which names appear in the log](https://tailscale.com/docs/how-to/set-up-https-certificates).
- On each computer that shares, run this in a terminal:

  ```sh
  tailscale serve --bg --https=8443 http://127.0.0.1:5386
  ```

  Uoink's reader listens only on `127.0.0.1:5386`. Serve forwards your private
  address to it. Settings shows the same command with the port in use. Run it
  again if the phone or the other computer can't connect.
- Don't use Tailscale Funnel. Funnel makes the address public.

The address Uoink accepts looks like
`https://computer.network.ts.net:8443`. Two paired computers must be on the
same Tailscale network.

## Turn it on

1. Open Settings > Library and export > Connected library and choose
   **Manage devices**.
2. Paste this computer's private address.
3. Tick the box that says you set up Tailscale Serve and want to share your
   saved words with devices you pair, then choose **Turn on sharing**.

Nothing is shared until you pair a device.

## Pair another computer

1. On the first computer, choose **Invite a computer** and copy the link.
2. On the second computer, turn on sharing. Paste the link under **Link from the
   other computer**, check the sharing permissions and choose **Join**.

A link works once and expires after five minutes. Creating a new link cancels
the old one. Anyone on your Tailscale network who has the link before then can
use it, so send it only to your own device.

If the link fails after a computer claims it, the first computer shows
**Waiting for confirmation**. Choose **Invite a computer** again and use the
new link. This replaces the unfinished pairing. Once both computers confirm
the pairing, a new invitation can't replace it.

Each paired computer updates the connected library about every 90 seconds
and when you choose **Update now**.

## Pair a phone

Create a phone link on a computer and scan the QR code with the phone's camera.
Tailscale must be running on the phone. The phone can search, read, copy and
open media. It can't change shelves, notes, pins or hidden saves, and it never
sees hidden saves. Pairing a new phone replaces the old one.

**Remove phone** on the computer stops that phone's access right away. A
request the phone had already sent gets no library data, and an answer on its
way is cut off. Pausing, disconnecting and quitting Uoink do the same for
every paired device. **Remove phone** also works while sharing is paused. On
its next request after sharing is on, the phone clears its key and its
offline copies.

## What crosses the connection

Each computer sends the other an allow-listed copy of each save:

- title, channel or show, type, save time, public source link and completeness
- transcript lines with their times, or the text body
- comment text, with each comment's ID and parent, but no author names
- shelves, pins with their notes, and notes added in the connected library
- a list of media files, with a label, type and size for each

Local file paths, transcript lines held for review, other sidecar fields, the
queue, settings and keys are not sent. A save larger than 8 MiB of text is
skipped. If a transcript becomes unreadable or held, its copy is removed.

Media bytes never sync. Thumbnails, highlight images, screenshots, video and
audio stay on the computer that saved them. They load in 256 KiB pieces only
when someone opens them, and only while that computer is online. The phone
asks the computer it paired with, which asks the other computer when the file
lives there.

## Where copies live

- `connected/device.json` in the Uoink data folder holds this computer's
  device ID, its private address and the pairing keys. Treat it like a
  password. Uoink writes it readable only by your account where the system
  supports that.
- The text copies and connected-library edits live in `index.db`, in tables
  kept apart from your own saves. They don't appear in the normal library,
  search or MCP tools. The `--connected` option on `uoink search`, `get`,
  `has` and `check` reads them, including while the other computer is offline.
- On the phone, the key stays in the browser. Choose **Remember this phone** to
  keep it after the tab closes.

## Offline copies on the phone

After you remember the phone, **Keep text offline** stores a save's text in that
browser. Media isn't stored. Anyone who can open that browser can read those
copies. Opening a kept save while connected refreshes it. If Uoink reports
that the save is hidden or missing, the phone removes its copy. If the
computer is asleep or sharing is paused, you can still read kept text.

**Forget phone** clears the key and every offline copy. Disconnecting on the
computer can't erase copies on an offline phone. Choose **Forget phone** on
that phone to clear them.

## Edits and deletes

Shelves, pins, notes and Hide in the connected library change only the
connected copies, on both computers. They don't move or change the original
save. Hide removes an item from connected search as each device updates.
A phone can still read its offline copy until it checks that item. Turn on
**Show hidden saves** on a computer to find it and restore it.

When you delete a save on its own computer, the next update removes its
connected copy. If both computers saved the same item, the copy stays while
either one still has it. A folder Uoink can't open for permission reasons
doesn't count as a delete.

## Pause and disconnect

**Pause sharing** stops the reader and updates. Pairings, copies and edits stay,
and you can still search the copies on this computer. **Resume sharing** starts
them again.

**Disconnect** first writes this computer's connected-library edits (shelves,
pins, notes and hidden saves) to `connected/my-edits-<device>.jsonl` in the
Uoink data folder. Uoink can't import that file yet. It then removes every
connected copy on this computer and forgets both pairings. If the file can't
be written, the pairing stays paused and nothing is removed.

Disconnect doesn't reach the other devices. The other computer keeps its copies
until you disconnect there too. Before it can pair with a different computer,
it has to disconnect.

If a disconnect stops halfway through, choose **Disconnect** again to finish.
Uoink keeps sharing paused until then. If the pairing file is gone but old
copies remain, choose **Keep existing copies** and restore
`connected/device.json` from a backup. Choose **Check status**. Check the
private address and paired devices before you choose **Resume sharing**.
If Uoink started without the file, checking a restored pairing leaves sharing
paused. If you set the unreadable file aside, **Check status** takes you
back to setup and keeps your edits.

If you want to start over, **Archive edits and start sharing** writes recovered
edits to `connected/my-edits-recovered-<id>.jsonl`, clears those old copies
and starts a new pairing. The archive can include edits from both computers.

## Restoring a backup

If you put an older `index.db` back on one of two paired computers, pair them
again. Until you do, they can stop updating each other, and the first changes
you make on the restored computer may not reach the other one. There may be no
warning. Some older shelves, pins and other changes from the backup can also
replace newer ones on the other computer. 3.21.0 behaves the same way.

1. Before you restore, choose **Pause sharing** on the other computer. Its
   copies then stay as they are, and you can still search, read and edit them.
2. Restore the backup.
3. On the computer you didn't restore, open the connected library and copy what
   you want to keep: notes, shelves and pins. Then turn on **Show hidden saves**,
   write down which saves are hidden and choose **Restore** on each one. You can't
   read a hidden save, its notes or its words until you do. Turn the option off
   again to see them.
4. On the same computer, compare the saves that came from the restored computer
   with what the backup has. Look for saves it doesn't have, and for older saves
   whose transcript was added or changed after the backup. Those keep their old
   date. The connected copy may be the only one Uoink can still open. Copy the
   words you need, or save the link again on the restored computer.
5. Choose **Disconnect** on both computers. This removes the connected copies,
   and what you added to them, from both. Each computer's own saves stay.
   A computer writes the changes you made on it in the connected library to a
   file. Uoink can't import that file, and it doesn't include changes made on
   the other computer.
6. Pair the computers again. Disconnecting also forgets a paired phone, so pair
   that again too. Then add your notes, shelves and pins back, and hide the saves
   you wrote down.

If you already restored without pausing, pause sharing on both computers now and
start at step 3.

A phone asks for each save directly, so a restore doesn't leave it out of step.
If you open a kept save that the restored computer no longer has, the phone
removes its offline copy.

Uoink doesn't try to catch the two computers up on its own. A change from the
backup would look newer than it is, and could replace a newer one on both
computers. Which version should win after a restore is still to be decided.

## What the reader promises

Two things hold whenever access changes, however busy Uoink is at that moment.

1. **Nothing more is sent.** From the moment you remove or replace a device,
   pause, disconnect or quit, Uoink hands no library data to the network for a
   request that was already under way. A request still waiting is refused. An
   answer being sent is cut off.
2. **One reader at work.** Uoink runs one private reader for a library at a
   time. Nothing a reader does to the things it shares (the pairing file, the
   library index, port 5386, an answer to a device) happens after another
   reader of the same library has started on them. Work that could still do
   so is counted, and the next reader waits for the count. While it waits it
   leaves all four alone.

What this does not cover:

- A part of an answer that the system had already taken for sending can still
  arrive. Answers leave in pieces of 64 KB, so that is at most the piece on its
  way and what the system holds.
- A request that was running when a reader closes gets time to end. That is
  usually at once. On Windows a wait on a device that has stopped responding
  ends after 12 seconds, and a lookup of the other computer's name can take as
  long as the system takes to answer. Until then Uoink doesn't open another
  reader for that library, and doesn't open its pairing file. The dashboard
  says the library is still open elsewhere in Uoink, or that it is restarting,
  and to try again. Port 5386 may still be in use for that long. A change you
  had already asked for, such as a note, may still finish. One you ask for in
  that moment is refused, so make it again afterwards.
- Two copies of Uoink running on the same data folder are not kept apart.
- If Uoink is interrupted at the instant a reader is starting (Ctrl+C in a run
  from source), the reader can be left half started. Restart Uoink.
- For developers: two `Service` objects are one library when they share an
  index object or a folder. If the folders can't be compared just now, they
  count as one and the newcomer waits. Two built by hand under different
  spellings of a folder that does not exist yet are not recognised as one.

## When something fails

| Message | What to do |
| --- | --- |
| The other computer didn't answer | Wake that computer and check Tailscale there. Words it already sent stay searchable. |
| The private reader port is busy | Close what is using port 5386, then choose Try again. The pairing is safe. |
| The private reader could not start | Choose **Resume sharing** to try again. The pairing is safe. |
| The connected library is restarting, or is still open elsewhere in Uoink | A request from before is still ending. Try again in a few seconds. |
| That link has expired or was already used | Make a new invitation on the other computer. Each link works once and expires after five minutes. |
| This connection needs a valid invitation or device key | Create a new link. Links expire after five minutes and work once. |
| Could not read the private pairing settings | Restore `connected/device.json` in the Uoink data folder from a backup, then choose Resume sharing. |
| Uoink couldn't read the other computer's changes | Check that both computers have the latest Uoink, then choose Update now. |
| The other computer needs to pair again | Disconnect on both computers and pair again. If you restored a backup, follow [Restoring a backup](#restoring-a-backup) first, because disconnecting removes your connected notes. |
