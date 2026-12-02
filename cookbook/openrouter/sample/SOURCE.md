# Sample data

The recipes run on this folder when you pass no `--item`. Both items were saved with Uoink and are NASA material. NASA does not endorse Uoink or this cookbook.

## episode/

- **Source:** NASA's Curious Universe, "How Machine Learning Helps Build Moon Maps", published 2026-12-01. Feed: https://www.nasa.gov/feeds/podcasts/curious-universe
- `audio.mp3` is the first 142 seconds of the episode, mono, cut at a cue boundary.
- `cues.json` is the whole 30 minute episode in the shape `uoink cues ITEM_ID` prints. The words come from the Whisper base model that ships with Uoink, run on an 8-core desktop CPU with no graphics card in use. It took 63 seconds for 30 minutes of audio. The mistakes in it are real ("terrorist walls" for "terraced walls"), which is what recipe 01 measures.

## video/

- **Source:** NASA Goddard, "Tour of the Moon in 4K", https://www.youtube.com/watch?v=nr5Pj6GQL2o. Credit: NASA's Goddard Space Flight Center/David Ladd and Ernie Wright. NASA states the video is public domain.
- `cues.json` is the caption track as `uoink cues` prints it.
- `pin.json` is a "Uoink this moment" pin at 2:12, where the narration reaches Tycho crater. Its link opens two seconds early.
- `frame.jpg` is the screenshot Uoink saved at 2:30: Tycho's central peak.

## edits/

Three NASA images for the edit comparison in recipe 06, with one instruction each in `tasks.json`.

- `rovers.jpg`: "Three Generations of Rovers in Mars Yard" (PIA15278). Credit: NASA/JPL-Caltech.
- `wheel.jpg`: Apollo 17 lunar roving vehicle close-up (AS17-137-20979). Credit: NASA.
- `crater.jpg`: the same Tycho crater frame as `video/frame.jpg`.
