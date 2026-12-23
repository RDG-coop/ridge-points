# Installing Ridge Points

## Installing a release (for anyone trying it)

1. **Add RDG's plugin repository** to QGIS (3.34 or newer, including QGIS 4), once: *Plugins › Manage and
   Install Plugins › Settings › Add*, with the URL
   `https://rdg-coop.github.io/RDG-Plugins/qgis/plugins.xml`.
2. **Install**: on the *All* tab, search for RidgePoints, *Install Plugin*. (Or from a zip: download
   `ridge_points-X.Y.Z.zip` from the newest of the GitHub repository's *Releases*, don't unzip it, and use
   *Install from ZIP*.) If you had Ridge-PCC (0.6 or before), uninstall it first:
   RidgePoints replaces it.
3. **Open the panel**: click the Ridge Points button in the toolbar (or *Plugins › RidgePoints*).
   *Advanced › Dependencies* lists anything missing on this computer, each with a button that
   installs it or says what to do.
4. **Install roofer** (for building roofs): the button in *Advanced › Dependencies*. It asks before
   downloading (about 20 MB, from roofer's GitHub releases) and puts it in the `ridge-points` folder in your home folder (or the folder you choose).
   Builds exist for Macs with Apple chips, Windows and Linux. Without it, buildings are their
   outlines only, and the panel says so.
5. **Install the scan engine** (only to build scans from Raven recordings): *Advanced › Dependencies ›
   Install scan engine*. It asks first, downloads its own Python and libraries (about 1 to 2 GB)
   into the `ridge-points` folder in your home folder (or the folder you choose), and changes nothing else. Building is slow (about five minutes of
   computing per minute recorded), keeps going if QGIS is closed, and picks up where it left off.
6. **PDAL** (the point cloud software the plugin runs) usually comes with QGIS and is found on its
   own. Only if a run says PDAL wasn't found: on a Mac, install Homebrew (https://brew.sh), then in
   Terminal `brew install pdal`; on Windows, the OSGeo4W installer › Advanced › the `pdal` package.
7. **Run it**: in *Step 1: Inputs*, choose the project folder and type a project code, add your ground
   scans (recordings or point cloud files) and the airborne scan, press *Assess* in *Step 3* to see
   what is needed, then *Step 4: Run*. Results go into `Lidar_<code>` in the project folder;
   *Step 5: Results › Load the results* puts them on the map. First-time steps: `docs/TESTING.md`.
8. **Fix trees** (optional): select trees from the state canopy on the map (Trees, DBH or Crowns layer, ticked first),
   then *Step 6: Post Processing › Merge selected* or *Reassess selected*. The edit is kept and the run repeats the
   trees step to apply it.

If something goes wrong, *Advanced › Diagnostics › Copy diagnostics* and paste it into your message (in a GitHub
issue, shorten the paths first: they can show your computer's folders).

To update: *Plugins › Manage and Install Plugins › Upgradeable*. For a build that is not released yet, *Update from
zip…* at the bottom of the panel.

### Before you run it

- Scans can come **raw or finished**, in feet or metres, in any ordinary coordinate system, one tile or several:
  choose the target coordinate system (*Step 1 › Settings*; your state plane) and the run converts copies of
  whatever isn't in it yet, heights included. A file with no coordinate system of its own uses the one set on its
  QGIS layer; a scan still in the scanner's own coordinates needs transform points. Ground scans can be run
  without an airborne scan, with a less certain ground away from where you walked.
- The source files are never changed. The plugin writes its results into two folders in the project
  folder. What it made on the way is deleted after a run that finishes; tick *Keep working files* (Step 4) for quicker
  reruns. The ground scans' build is kept until *Results › Clear working files*; *Run New* starts over (the earlier folders are renamed, not deleted).
