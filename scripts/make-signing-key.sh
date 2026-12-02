#!/bin/sh
# Creates a passphrase-less GPG key used ONLY to sign this app's Flatpak repository,
# and stores it as the FLATPAK_GPG_PRIVATE_KEY secret of the GitHub repo.
# Run once, on your own machine, from inside the repository checkout. Needs gpg and gh.
set -eu
HOME_TMP=$(mktemp -d); trap 'rm -rf "$HOME_TMP"' EXIT
export GNUPGHOME="$HOME_TMP"
gpg --batch --quiet --passphrase '' --quick-gen-key "TopTes Data Export Flatpak signing" ed25519 sign never
gpg --batch --armor --export-secret-keys | gh secret set FLATPAK_GPG_PRIVATE_KEY
echo "Secret FLATPAK_GPG_PRIVATE_KEY set. Public key fingerprint:"
gpg --list-keys --with-colons | awk -F: '/^fpr/{print $10; exit}'
echo "Back up the key if you like:  (it is deleted from this machine now)"
