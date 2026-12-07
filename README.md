# Foot 3D Viewer

An interactive 3D viewer of a left foot with three metatarsal fractures, before and after surgical
fixation (plate and screws on the 1st metatarsal, a K-wire in the 2nd, a hairline crack in the 3rd).
Runs in the browser with [three.js](https://threejs.org/), with no build step.

> **Illustrative teaching model of a typical case. Not a real patient and not for diagnosis.**

**Live demo:** <https://mokshsuthar.github.io/foot-fracture-viewer/>

## Features

- Before / after surgery timeline: displaced fragments move back into place, swelling and bruising fade,
  implants and stitches appear
- Layers for skin, muscles and tendons, bones, implants and wound closure, each with its own opacity
- X-ray look, slice planes (sagittal / coronal / axial), numbered findings, click any part to name it
- Medical-workstation style interface: orientation letters, live viewport readouts, scale bar,
  light and dark themes, collapsible panels, works on phones

## Run it locally

```bash
python3 dashboards/foot_fracture/serve.py
```

Then open <http://localhost:8770/>. (Any static file server from the repo root works too.)
three.js is loaded from the jsDelivr CDN, so the first load needs an internet connection.

## Layout

| Path | What it is |
| --- | --- |
| `dashboards/foot_fracture/` | The viewer (HTML, CSS, JS) |
| `exports/foot_fracture/` | The model (`.glb`) and its layers, labels and findings (`.json`) |
| `scripts/assets/foot_fracture.py` | Blender build script for the whole model |
| `scripts/foot_fracture/` | Skin-to-skeleton fit (`fit.py`, `anatomy.py`, `solve_fit.py`, `fit_params.json`) |
| `references/bodyparts3d_left_foot/` | BodyParts3D bone / muscle / tendon meshes used by the build |

## Rebuilding the model

Needs Blender 5.x (the scripts call `/Applications/Blender.app`; edit `scripts/blender.sh` elsewhere)
and a foot skin sculpt as an OBJ, which is **not** included in this repo.

```bash
./scripts/blender.sh scripts/assets/foot_fracture.py -- work path/to/foot_sculpt.obj
./scripts/blender.sh scripts/foot_fracture/solve_fit.py -- cache/foot_fracture/skin_work.blend
./scripts/blender.sh scripts/assets/foot_fracture.py
```

The first command makes a decimated skin cache, the second fits the BodyParts3D skeleton inside it
(writes `scripts/foot_fracture/pushout.npz` and updates `fit_params.json`), and the third builds and
exports the model. The fit constants in `scripts/foot_fracture/fit.py` (toe boundaries, lengths) were
measured on the original sculpt and may need adjusting for a different one.

## Credits and licences

- **Anatomy:** bones, muscles and tendons from
  [BodyParts3D](https://lifesciencedb.jp/bp3d/), © The Database Center for Life Science,
  licensed under [CC Attribution-Share Alike 2.1 Japan](https://creativecommons.org/licenses/by-sa/2.1/jp/deed.en).
  The model in `exports/` is derived from it and is shared under the same licence.
- **Rendering:** [three.js](https://threejs.org/) (MIT), loaded from a CDN.
- **Code:** MIT, see [LICENSE](LICENSE).
