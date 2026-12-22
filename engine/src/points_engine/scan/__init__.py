"""Scan pipeline: RayStudio / 3DMakerPro ROS 1 bags -> point cloud, splats, mesh.

One module per stage. Each stage reads the previous stage's files from the
project's work folder, writes its own, and is skipped if its 'done' marker
exists, so a run can be stopped and resumed (the laptop design rule).
See scan/PIPELINE.md.
"""
