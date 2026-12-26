# camou-cli

Anti-detect browser CLI and daemon powered by CamouBrowser (Camoucat and Camouwolf).

## Quick start

```bash
# Download the default browser binary (Camoucat / Firefox-based)
camou install

# Bind a shell function (`mycamou` by default) to a fresh Session on a Shared Browser.
# In fish: camou --share work bind | source
eval "$(camou --share work bind)"

# Open a URL in a Tab (launches the Shared Browser if it isn't running yet)
mycamou open https://example.com

# Inspect interactive elements and their @ref IDs
mycamou snapshot -i

# Interact using @ref IDs from the snapshot
mycamou click @e1
mycamou type @e2 "hello" --submit

# Close this Session (the Shared Browser stays up while other Sessions remain)
mycamou quit
```
