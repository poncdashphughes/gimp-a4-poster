# A4 Poster Print for GIMP 3

Print any image as a big poster across several A4 sheets, straight from GIMP.
The plug-in scales the image up, splits it over a grid of sheets with crop marks
and overlap guides, and either saves a print-ready PDF or opens the print
dialog. It can also export the image's outline as SVG and DXF cut paths for a
CNC router or laser cutter.

**Version 1.0.0**: needs GIMP 3.0 or newer (tested on GIMP 3.2.8).

---

## Install

1. Download and unzip `gimp-a4-poster-1.0.0.zip`.
2. Run the installer for your system:

| System | How |
|---|---|
| **Windows** | Double-click **`install.bat`** |
| **Linux**, including **Steam Deck / SteamOS** (distro package, Flatpak or Snap) | In a terminal, in the unzipped folder: `./install.sh` (see below for SteamOS) |
| **macOS** | In Terminal, in the unzipped folder: `bash install.sh` |

3. Restart GIMP.

### Steam Deck / SteamOS (and other Flatpak systems)

1. Switch to **Desktop Mode**.
2. Unzip the download (right-click it ▸ **Extract ▸ Extract archive here**).
3. Right-click the unzipped `gimp-a4-poster-…` folder ▸ **Open Terminal Here**.
4. Type `./install.sh` and press Enter.

If GIMP isn't installed yet, the installer offers to install it from Flathub
for you (answer **Y**). It needs no `sudo` and doesn't touch SteamOS's
read-only system. Start GIMP from the application menu under **Graphics**.

The installer finds every GIMP 3 profile on your machine and copies the plug-in
into each. It needs no admin rights. Run it again to update.

**To uninstall:** `./install.sh --uninstall` (Linux/macOS) or
`install.bat -Uninstall` (Windows).

<details>
<summary>Manual install</summary>

Copy the whole `a4-poster-print` folder (the folder, not just the `.py` file)
into GIMP's `plug-ins` folder, then restart GIMP. To find that folder, open
**Edit ▸ Preferences ▸ Folders ▸ Plug-ins**. Typical locations:

- Windows: `%APPDATA%\GIMP\3.0\plug-ins\`
- Linux: `~/.config/GIMP/3.0/plug-ins/`
  (Flatpak: `~/.var/app/org.gimp.GIMP/config/GIMP/3.0/plug-ins/`)
- macOS: `~/Library/Application Support/GIMP/3.0/plug-ins/`

Use `3.2` in place of `3.0` if that's your GIMP version. On Linux and macOS,
make the file executable: `chmod +x a4-poster-print.py`.
</details>

---

## Use

Open an image and choose **File ▸ Print as A4 Poster…**

The dialog has the settings on the left and a **live preview** on the right.
The preview opens on the *assembly map*:

- Click a sheet on the map to see that page exactly as it will print.
- Use ◀ ▶ to step through the pages.
- Drag to move the image, and scroll to zoom.

### Settings

| Setting | What it does |
|---|---|
| **Units** | mm, cm, m, inches or feet. Used for poster width, margin, overlap and outline offset. Switching unit converts the values already entered. |
| **Size by** | *Sheets across*: you pick the columns and the rows follow. *Sheets down*: the opposite. *Fit inside columns × rows*: a fixed grid. *Poster width*: an exact width. |
| **Fill all sheets (crop edges)** | Enlarges the image to cover the whole grid with no blank areas, cropping what spills over. |
| **Zoom (%)** | Scales the image on the fixed grid. Over 100% crops the edges. |
| **Horizontal / vertical position** | Chooses which part of the image is kept when it's cropped. −100 keeps the left/top edge, 0 keeps the centre, 100 keeps the right/bottom edge. You can also drag in the preview. |
| **Sheet orientation** | Portrait, landscape, or automatic (whichever needs fewer sheets). |
| **Blank sheets** | Leaves out sheets with nothing to print: sheets the image doesn't reach, and (by default) sheets that only show plain white background. The remaining sheets are renumbered, and the map greys out the skipped ones. |
| **Margin** | Blank border on each sheet. Most home printers can't print to the edge, so keep this at 5 mm (0.2 in) or more. |
| **Overlap** | Strip of image repeated on neighbouring sheets, so they can be glued with no gap. |
| **Print resolution (dpi)** | Each sheet's piece of the image is resampled to this, so small images don't print blocky. 0 keeps the original pixels. |
| **Add assembly map page** | First page shows the whole poster with numbered sheets. |
| **Output** | Save PDF, print now (system print dialog), or both. |

The **Result** box shows the grid, poster size, effective resolution (with a
warning if it'll look soft), how much is cropped, and how many blank sheets
are skipped.

### Printing it right

- **Print at 100% / "Actual size"**. Don't use "Fit to page", or the sheets won't line up.
- Each sheet has crop marks at the corners of its printed area. Its label says
  which sheet it is and which edges to trim.
- **To assemble:** trim the left and top margins off every sheet except those
  in the first column/row. Lay each sheet over its neighbour so the trimmed edge
  meets the grey dashed overlap ticks, then glue or tape it. The map page shows
  where each numbered sheet goes.

---

## CNC outline export

Tick **Export CNC outline (SVG + DXF)** to trace the outline of the image's
subject into cut paths at the poster's real size. The preview shows the
outline as a green dashed line.

| Setting | What it does |
|---|---|
| **Outline of** | *Subject*: uses the image's transparency if it has any. Otherwise it uses the background colour, flood-filled in from the corners, so light details inside the subject stay part of one piece. *Current selection*: traces whatever you selected in GIMP, which gives full control. |
| **Background tolerance (%)** | How different from the background a colour must be to count as the subject. Raise it if the outline catches background noise or JPEG artefacts. Lower it if parts of the subject go missing. |
| **Outline offset** | Extra border around the subject, in the chosen unit. Useful for a mount, or to leave room for the cutter. |

Two files are saved next to the PDF:

- **`…-outline.svg`**: smooth Bézier curves, sized in millimetres. Good for
  laser software (LightBurn), Easel, Carbide Create and Inkscape.
- **`…-outline.dxf`**: closed polylines in millimetres (R12 format), Y axis up.
  Good for Fusion, VCarve, LibreCAD and most CAM software.

Both files cover the part of the image that's on the poster, at the same size
as the printed sheets. That means the paper poster doubles as a full-size
template for the cut piece.

The export is the cut *shape* only. Set tool size, kerf/tool-path offset,
depth and tabs in your CAM software as usual.

---

## Troubleshooting

- **The menu item doesn't appear.** Check the plug-in is in its own folder
  (`plug-ins/a4-poster-print/a4-poster-print.py`) and, on Linux/macOS, that the
  file is executable. Then restart GIMP. Plug-ins that fail to start are listed
  if you launch GIMP from a terminal.
- **"A4 Poster Print needs pycairo".** Your GIMP build lacks the Python cairo
  bindings. On Linux, install `python3-cairo` (Debian/Ubuntu) or `python-cairo`
  (Arch/Fedora), or use the Flatpak GIMP, which includes them.
- **Sheets don't line up.** The PDF was scaled when printing. Re-print at 100%
  / Actual size.
- **SteamOS: "Permission denied" running `./install.sh`.** Run `bash install.sh` instead.
- **"Print now" shows no printers** in Flatpak GIMP. Save the PDF and print it
  from your PDF viewer, or check the printer is set up in your system's
  printer settings.

## Licence

MIT — see `LICENSE`.
