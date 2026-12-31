# Brand assets

The square symbol is the integration icon. The horizontal wordmarks pair the same symbol with the project name in Inter Bold. Use the dark variant on dark surfaces. Keep the icon legible at small sizes.

The SVG files reference the high-resolution component icons by relative path. Open them from a full checkout. Install Inter Bold before exporting. Use a transparent background, 128 pixels high for the standard logo and 256 pixels high for the double-resolution logo. Export both themes into the component's brand folder. One icon serves both themes. Icons are 256 and 512 pixels square. Keep any component-level copies in sync.

Run `python tools/package.py` after staging changes. Inspect both themes in the archive and the installed integration.
