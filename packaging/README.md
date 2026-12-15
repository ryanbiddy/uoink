# Package manager manifests

The Homebrew cask and WinGet manifests use the installers from
[Uoink 3.21.0](https://github.com/ryanbiddy/uoink/releases/tag/v3.21.0).
Compare both installer hashes with the release’s
[SHA256SUMS.txt](https://github.com/ryanbiddy/uoink/releases/download/v3.21.0/SHA256SUMS.txt)
before updating either package.

## winget (Windows)

The [3.21.0 manifests](winget/manifests/r/ReplayRyan/Uoink/3.21.0/) include
the version, installer and en-US locale files. WinGet validated all three locally.
Microsoft reviews submissions separately.

The installer runs per user and adds `uoink` to PATH. A silent install skips
the browser button setup.

### Submit a version

1. Run `winget validate --manifest winget/manifests/r/ReplayRyan/Uoink/3.21.0`
   from this directory. Test the silent install in Windows Sandbox.
2. Copy the version directory into a fork of
   [microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs)
   at `manifests/r/ReplayRyan/Uoink/3.21.0/`.
3. Open one pull request for this version. The contributor must handle any
   license agreement that Microsoft requests.

The Windows installer is unsigned. Review the scan results and silent install
log before merging.

## Homebrew (Mac)

On an Apple silicon Mac with macOS 15 or later, run

```sh
brew install --cask ryanbiddy/uoink/uoink
```

The [cask](homebrew/Casks/uoink.rb) installs Uoink from the notarized disk
image and links the `uoink` command. Uninstalling removes the app and leaves
the library in `~/Library/Application Support/Uoink`.

For each release, update `version` and `sha256` here and in the
[public tap](https://github.com/ryanbiddy/homebrew-uoink/blob/main/Casks/uoink.rb).
Compare the two files before publishing the tap. On a Mac, check the updated
cask with `brew audit --cask --strict --online ryanbiddy/uoink/uoink` and
`brew style Casks/uoink.rb` from the tap checkout.

## npm

The [npm wrapper](npm/) downloads the installer and checks its SHA-256.
Keep its version in sync with the repository’s `VERSION` file and run
`node --test` from `packaging/npm`. Publishing the desktop release leaves
[npm publication](npm/PUBLISH.md) to the package owner.
