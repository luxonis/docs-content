# ImgTransformation figures

Generates the SVG figures of the ImgTransformations pages in
`assets/static/images/software/depthai/img-transformations/`.

Every box, point and frame outline in the figures is computed with depthai, so
rerun the scripts after a depthai release that changes the geometry:

```bash
pip install depthai
python tools/img_transformation_figures/overview.py
```

Each script prints the depthai version and the measured values it drew.
The figures use a fixed light palette from `svg.py`, because the docs site has
no dark theme.
