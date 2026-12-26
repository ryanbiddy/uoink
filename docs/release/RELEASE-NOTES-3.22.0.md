# Uoink 3.22.0

Uoink is a free app for people who learn from YouTube videos and podcasts. You give it a link. It saves the words on your own computer, so weeks later you can type a few words you remember and land on the minute they were said. You can also connect Claude, ChatGPT or Cursor and ask it to find the line for you.

**X posts save again.** Around December 18, X closed the public lookup Uoink used, and X posts and videos stopped saving. Update to this version to save public ones again. Each link saves one post.

**Your first save is easier.** Setup used to ask you to add the browser button before you could paste a link. Now it opens on the paste box.

## Do this first

1. Download one file from the table at the bottom of this page. On Windows 10 or 11 that's `Uoink-Setup-3.22.0.exe`. On a Mac with Apple silicon and macOS 15 or later it's `Uoink-3.22.0-macos-arm64.dmg`, which is a preview. There's no version for Intel Macs. You don't need the other files to start.
2. On Windows, [check the file](#check-your-download), then open it. The installer isn't signed, so Windows may say "Windows protected your PC". If the check matched, choose **More info**, then **Run anyway**. Stop if the check didn't match or the warning says anything different. On a Mac, open the file, drag Uoink to Applications and open it from there.
3. Paste one YouTube link into the box that opens. No link handy? Choose **Save a 19-second video**.
4. When it finishes, choose **Open it** to read your first save. The browser button and the AI connection come next, and you can skip both.

**Already have Uoink?** On Windows, close the AI apps connected to Uoink (Claude, Codex, Cursor and so on), then choose **Update now** in Settings. On a Mac, choose **Download update**, then quit Uoink and drag the new version to Applications. Your library stays where it is. Then open your AI apps again.

## What works now

- **X posts and videos save.** Uoink reads a public post from X's own embed service and gets the video separately. That service shows one post at a time, so the save warns you when it can't check the rest of a thread, or when X cut the text short. If X won't show the post, the save says it may be deleted, protected or from a suspended account.
- **Long videos open properly.** Videos of about an hour or more used to open as a wall of raw text. They now open in the Reader with their screenshots, including ones you saved before.
- **Uoink warns you when captions stop early.** If captions end before 90% of a video that is ten minutes or longer, the `uoink` command and your AI app say so, for example "The captions stop at 0:39 of 30:00". Your transcript isn't changed. There's one gap, in the known issues below.
- **YouTube live links.** A `youtube.com/live/` link saves once the stream has become a replay.
- **More tools in Claude Desktop, ChatGPT and Cursor.** The standard connection now lets them save X posts, Reddit threads, notes and articles, check whether you already saved a link, and watch a playlist for new videos.

## What was broken and is fixed

- On Windows, turning speech into text could wait forever, so an X video, a podcast or a video without captions was saved without its words. To fill in saves that missed theirs, open **Settings**, then **Library and export**, and press **Start** under **Transcribe saves that have no words**.
- With no internet, Uoink tells you to check your connection. It used to say YouTube wouldn't hand the video over.
- A link to a channel, a search or YouTube's home page now says to open a video first.
- If yt-dlp, ffmpeg or ffprobe is missing, the message names the one you need.
- Saving a link you had removed brings it back. It used to stay hidden.
- Very long video titles no longer break a save on Windows.
- An AI app you connect before your first save sees an empty library, not an error.
- Right-click **Paste** works in Uoink's own windows on Windows.
- You can remove a paired phone while sharing is paused.

Two fixes are in the browser button: unticking a screenshot now removes the one you unticked, and sending your Reddit saves no longer adds threads that a saved post only links to. The button that comes with this app has both. The Chrome Web Store copy is still 3.21.0 and gets them in its next update.

## Safer by default

- On Windows, no other program can listen on Uoink's local address while Uoink is running.
- Uoink no longer looks for yt-dlp, ffmpeg or ffprobe in the folder it was opened from. The Windows and Mac apps use the copies that come with them.
- Downloaded audio and video are read as media only, so a website can't use a disguised file to make Uoink open something else.
- When an AI app reads your library, more replies tell it that saved text is only text, and not to follow instructions inside it.

## Known issues

- **Captions that stop early can still count as complete.** You get the warning above, but a search result or `uoink has --complete` can still call that save complete. Check the last timestamp before you rely on it.
- **Restoring an older library on one of two paired computers** can stop the two from updating each other, sometimes without a warning. Pause sharing on the other computer before you restore. Afterwards, copy the notes, shelves and pins you added in the connected library, disconnect both and pair them again. Disconnecting removes those notes, shelves and pins. [The steps are here](https://github.com/ryanbiddy/uoink/blob/v3.22.0/docs/connected-library.md#restoring-a-backup). 3.21.0 has the same problem.
- **Going back to 3.21.0 on paired computers.** After you install 3.22.0 on paired computers, don't go back to 3.21.0. An older transcript could replace a newer one if both computers saved the same video.
- **A Windows update can stop half way.** This happens when another program is using Uoink's files, such as an AI app connected to Uoink. If Uoink doesn't come back after an update, close those apps and run the 3.22.0 installer again.
- **The Windows installer isn't signed,** so Windows warns you the first time. [Check your download](#check-your-download) before you open it.
- **Some X quote posts stay short.** You can turn on FxTwitter, an outside service, to fetch posts X cuts short. For some posts that quote another post, Uoink doesn't use FxTwitter's text and keeps the shorter text from X. The save says so. Both FxTwitter switches are off unless you turned them on.
- **An X post with two or more videos saves badly.** You get the post's words, but the videos become one item with no length and no transcript.
- **An X post with a GIF saves its words only.**
- **X Article links don't save from a pasted link.** Open the Article in your browser and use the Uoink button there.
- **Transcribe again can fail on an X video that has comments.** Your old transcript stays. 3.21.0 does the same.
- **Video files kept from X have no sound.** This only applies if you turned on `keep_media`, which is off by default, for example to hand clips to Zing. In 3.22.0 those X clips are silent. The post's words and the transcript still save.
- **X links don't work in the setup box.** Start with a YouTube link there, then paste X links in the dashboard.
- **The Mac app is a preview.** It has had less testing than the Windows app.
- **Private and age-restricted YouTube videos can't be saved,** because Uoink never signs in to YouTube.

## For people who use it with an AI or a script

The MCP server offers 100 tools by default, 42 with `UOINK_MCP_TOOLSET=core` (it was 36), 9 with `search` and 7 with `research`. Failed saves can now return `media_requires_ytdlp` or `media_requires_ffmpeg`, and an unknown tool name returns `unknown_tool`. An X post that X's embed service won't show returns `not_found`. Video capture uses yt-dlp 2026.12.06. The database schema stays at version 46. Uoink adds caption coverage to older saves in the background, and removes saved and cancelled queue rows 30 days after they finish. The [changelog](https://github.com/ryanbiddy/uoink/blob/v3.22.0/CHANGELOG.md) has every change.

## Check your download

Download `SHA256SUMS.txt` from this release. On Windows, open PowerShell in your downloads folder and run:

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath './Uoink-Setup-3.22.0.exe').Hash
```

Compare it with the line for that file. If they differ, don't open the file.

| File | Who it is for | Size | SHA-256 |
| --- | --- | --- | --- |
| `Uoink-Setup-3.22.0.exe` | Windows 10 or 11 | 578,076,764 B | `42ba2e534a519af2f358c95e519beecb6f647db918567f31306b321b5bb7cf59` |
| `Uoink-3.22.0-macos-arm64.dmg` | Mac with Apple silicon | 543,422,132 B | `8dae581edb82a9ee0cabc12d29db04a3ac54be5c8e2bced603d76dc4cade821a` |
| `uoink-3.22.0.mcpb` | Optional: adds Uoink to Claude Desktop on Windows | 129,683 B | `6148c8a86aac2567215355e74f6284f992cab009809a1a5dad43451897907867` |
| `uoink-3.22.0-macos.mcpb` | Optional: adds Uoink to Claude Desktop on a Mac | 127,197 B | `52403f42b513cecc2130e0e2a943be03ed2ef764af433e553f68e54c133615a4` |
