# Security

## Reporting

Open a private security advisory on the GitHub repository, or contact the
maintainer directly. Please do not open a public issue for a vulnerability.

## Credentials

NINA reads all secrets from the environment. Never commit a `.env` — it is in
`.gitignore`, and `nina doctor` redacts every secret before printing config.

### Rotate the keys that were committed to this repository

An early commit in this repository's history (`81e80c1`) contained a real `.env`
with a live LiveKit API key and secret and a Google API key. The file was deleted
in a later commit, **but deleting a file does not remove it from git history** —
anyone who clones the repository can still read those values.

If they have not already been rotated:

1. Revoke and reissue the LiveKit API key and secret at
   <https://cloud.livekit.io> (project settings → Keys).
2. Revoke and reissue the Google API key at <https://aistudio.google.com/apikey>.
3. Optionally purge the blob from history with
   [git-filter-repo](https://github.com/newren/git-filter-repo) and force-push.
   Rotation is what actually protects you; purging only limits further exposure.

## Notes

- The memory store at `NINA_MEMORY_PATH` holds whatever a user asked NINA to
  remember, in plaintext JSON. Treat it as personal data: it is gitignored by
  default, and it should not be committed or shipped inside an image.
- The feedback database at `NINA_FEEDBACK_PATH` stores numerical preference updates
  scoped to the configured user and model. A hosted speech or language provider
  receives the conversation and any tool results used during that conversation.

## Local Windows access

Desktop actions run under the signed-in Windows account in `nina console`,
`nina listen` (also `nina jarvis`), and `nina windows`. Listen mode processes audio locally while the
command is running and releases the microphone during playback. Standby clears
the previous file-search context. Connected rooms receive the usual conversation tools. The
worker checks the launch mode and LiveKit's local job flag before registering
desktop tools. Room names and spoken requests cannot grant access.

`NINA_WINDOWS_ACTIONS` sets the named actions that can run automatically. File
search returns matching names under `NINA_WINDOWS_SEARCH_ROOTS` and skips
hidden entries, symbolic links and junctions. Diagnostics use fixed Windows
programs and arguments. The `open_app` approval launches registered Start menu
entries, including terminals. Chrome navigation checks which app has focus and
uses fixed shortcuts or named links and download buttons inside the active page.
Direct HTTP(S) downloads go into the owner's
Downloads folder. Windows volumes that support named streams also receive an Internet zone marker. Existing files keep
their names and contents. Nina asks Windows to collect network credentials and
pairing confirmations. Set `NINA_WINDOWS_ACTIONS=none` to turn off desktop
access. [Configuration](.env.example)
