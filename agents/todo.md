# To do

Planned work, not yet started. Move items into the code (and delete them here) as they're done.

- **Improve release and install paths** — the tag-driven release (`release.yml`), PyInstaller
  binaries for macOS/Linux x64, and `install.sh` are in place. Remaining, additive work:
  - **Windows x86_64 target** — add `windows-latest` to the `binaries` matrix in
    `release.yml`, producing `stello-windows-x86_64.exe`, and extend the asset detection in
    `install.sh` (and the new `install.ps1` below).
  - **`install.ps1`** — a PowerShell twin of `install.sh` for Windows (`irm … | iex`): detect
    arch, download the `.exe` and `SHA256SUMS`, verify, install under `%USERPROFILE%\.stello\bin`,
    add it to the user PATH, and warn on missing `git`/`uv`.
  - **Homebrew tap** — a `nikovacevic/homebrew-tap` formula so `brew install nikovacevic/tap/stello`
    works; the formula can declare `git` as a dependency. Automate the formula version/sha bump
    from the release workflow.
  - **macOS notarization** — sign and notarize the macOS binaries (needs an Apple Developer
    account, ~$99/yr) so binaries downloaded via a browser clear Gatekeeper. Not needed for the
    `curl … | sh` path, which escapes the `com.apple.quarantine` bit; document `xattr -d
    com.apple.quarantine` as the interim escape hatch for direct downloads.
  - **Build-provenance attestation** — add `actions/attest-build-provenance` for the release
    artifacts (wheel, sdist, and binaries) for supply-chain integrity; optionally sign
    `SHA256SUMS` with cosign or minisign.

- **Test on a company network** — run stello from behind a corporate proxy or VPN. Everything depends
  on mise being able to download tools, so a failure could change the design. Checked so far: curl, uv,
  and npm use the proxy settings, against a local proxy that refuses everything. Not checked: mise's own
  downloads through a proxy, and company certificates. On such a machine, install this project, whose
  apps between them download everything stello can need:
  ```bash
  mkdir proxy-test && cd proxy-test && git init -q
  echo "cowsay" > requirements.txt
  cat > stello.yaml <<'EOF'
  applications:
    - {name: python, dir: ., runtime: python@3.13, dependencies: ./requirements.txt, run: cowsay -t works}
    - {name: node, dir: ., runtime: node@24, build: npm view ms version, run: node -v}
    - {name: tool, dir: ., runtime: python@3.13, tools: [pandoc@3], run: pandoc --version}
  EOF
  git add . && git -c user.name=test -c user.email=test@example.com commit -qm test
  cd .. && stello install proxy-test ./proxy-test
  ```

- **EXAMPLES.md — end-to-end use-case walkthroughs** — add a top-level `EXAMPLES.md` that
  steps through common workflows narratively, tying together `init`, ref-based development,
  tag versioning, `run`, and `update`. Anchor example: a financial-services team of three that
  needs to vibe-code, share, and run applications — how they initialize their project(s), how
  they develop apps within them (feature branches), how they version them (tags), how they run
  them, and how they update them.

- **Add `stello tidy` command to clean up internal git repo state** - as projects get updated
  to different refs, it's possible that we will end up with messy git state. Investigate whether
  or not that is the case. If it is, make a command that cleans up all the hanging refs, leaving
  only the HEAD state.

- **Disk usage per project** — show how much disk space each project uses, in the CLI, the
  terminal panel (TUI), and the dashboard. Put the measurement in `stello.core` so all three
  report the same numbers. Count the clone plus what running its apps adds inside it (`.venv`,
  `node_modules`, build output). Tools and caches are shared
  between projects, so show those as a separate total rather than charging
  them to each project. To decide: the CLI shape (a new command, or part of `stello describe` /
  `stello projects`).

- **Rewrite the dashboard as a JavaScript app** — replace the Python/NiceGUI dashboard
  (`apps/stello-dashboard`), ideally with a standalone Electron app. To decide:
  - **How it talks to stello.** Today the dashboard imports `stello.core` directly, which a
    JavaScript app can't do. It needs another interface, such as `--json` output from the CLI,
    including a way to launch apps, stream their logs, and stop them.
  - **How it ships.** It can now be an ordinary stello app, since stello runs Node apps. As a standalone download, it needs its own builds,
    updates, and macOS signing (see "macOS notarization" above), and `product.md` would need
    updating, since it says the control panels are ordinary stello apps.
