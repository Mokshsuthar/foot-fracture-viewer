# Foot 3D Viewer

![The 3D viewer showing the left foot after surgery, with see-through skin, the plate and screws, the K-wire and numbered findings](docs/images/hero.jpg)

An interactive 3D viewer of my own left foot: three broken metatarsals, before and after surgery
(plate and screws on the 1st metatarsal, a K-wire in the 2nd, a hairline crack in the 3rd).
Runs in the browser with [three.js](https://threejs.org/), with no build step.

**Live demo:** <https://mokshsuthar.github.io/foot-fracture-viewer/>

## The story

I recently had an accident and broke bones in my left foot. The doctor ordered three months of bed rest,
and I was bored within six days.

I wanted to know how badly I was hurt and what the surgery had actually fixed inside. X-rays are
hard to read and don't tell you much, so I gave my before-surgery and after-surgery X-rays and CT
scan to [Claude](https://www.anthropic.com/claude-code) and asked it to build a creative dashboard
where I could explore it all in 3D. This repo is the result.

### My scans (personal details blurred)

<table>
  <tr>
    <td width="36%"><img src="docs/images/xray-before-surgery.jpg" alt="X-ray film of the left foot before surgery, two views; the 1st metatarsal is broken and shifted. Name, ID, date and hospital are blurred."></td>
    <td width="36%"><img src="docs/images/ct-before-surgery.jpg" alt="Printed sheet of 3D CT renderings of the foot bones before surgery, nine angles. Name, ID, birth date and hospital are blurred."></td>
    <td width="28%"><img src="docs/images/xray-during-surgery.jpg" alt="X-ray on a monitor during surgery showing a long plate with screws along the 1st metatarsal and a straight K-wire in the 2nd."></td>
  </tr>
  <tr>
    <td align="center">X-ray, before surgery</td>
    <td align="center">CT 3D, before surgery</td>
    <td align="center">X-ray during surgery</td>
  </tr>
</table>

### What the 3D model shows

![Before surgery: the real X-ray next to the 3D model, with the broken 1st and 2nd metatarsals shifted out of line](docs/images/before-xray-vs-3d.jpg)

![After surgery: the X-ray from theatre next to the 3D model, with the plate, screws and K-wire holding the bones in line](docs/images/after-xray-vs-3d.jpg)

- **1st metatarsal:** a slanting, multi-piece break near its base that had shifted out of line. Fixed with a plate and six screws.
- **2nd metatarsal:** broken at the neck, just behind the toe joint. Held with one K-wire.
- **3rd metatarsal:** a hairline crack that had not moved. No metal needed.

> The 3D model is not a scan of my exact bones. It is a standard anatomy library (BodyParts3D)
> shaped and posed to match what my X-rays and CT show. **An illustration, not for diagnosis.**

### More views

| X-ray look | Muscles and tendons | Before surgery: swelling and bruising |
| --- | --- | --- |
| ![X-ray mode: bones and metal glowing through a faint skin outline](docs/images/xray-mode.jpg) | ![Inner side view with muscles and tendons over the bones and the plate](docs/images/muscles.jpg) | ![Light theme: the foot before surgery, swollen and bruised over the broken bones, with numbered markers](docs/images/swelling-light.jpg) |

## Features

- Before / after surgery timeline: displaced fragments move back into place, swelling and bruising fade,
  implants and stitches appear
- Layers for skin, muscles and tendons, bones, implants and wound closure, each with its own opacity
- X-ray look, slice planes (sagittal / coronal / axial), numbered findings, click any part to name it
- Medical-workstation style interface: orientation letters, live viewport readouts, scale bar,
  light and dark themes, collapsible panels, works on phones

## Built with

### 3D model (offline build)

| Technology | Used for |
| --- | --- |
| [Blender](https://www.blender.org/) 5.3 | Builds the whole model headless from Python scripts; EEVEE for check renders |
| Blender Python API (`bpy`, `bmesh`, `mathutils` BVH trees) | Mesh editing: cutting fracture fragments, plate, screws, K-wire, sutures, incisions, inside/outside tests |
| [NumPy](https://numpy.org/) | Skin-to-skeleton fit, warping, push-out field, vertex colour painting (bruising, swelling) |
| [BodyParts3D](https://lifesciencedb.jp/bp3d/) | Anatomical bone, muscle and tendon meshes (STL) |
| [glTF 2.0](https://www.khronos.org/gltf/) / GLB | Model format, exported with the Khronos glTF Blender I/O add-on (custom per-vertex attributes for the before-surgery look) |
| [Draco](https://google.github.io/draco/) (`KHR_draco_mesh_compression`) | Geometry compression for the web (16.7 MB down to 2.4 MB) |
| JSON | Layers, labels, part descriptions, before-surgery transforms and findings |

### Viewer (browser)

| Technology | Used for |
| --- | --- |
| [three.js](https://threejs.org/) r170 | WebGL rendering: `WebGLRenderer`, physical materials, `PMREMGenerator` + `RoomEnvironment` lighting, `Raycaster` picking, clipping planes |
| three.js add-ons | `OrbitControls` (rotate / zoom / pan), `GLTFLoader` + `DRACOLoader` (model loading and decoding) |
| GLSL shaders | Custom `ShaderMaterial`s for the X-ray look and the 3D dot globe; `onBeforeCompile` patches for skin swelling, bruising and see-through rim |
| HTML, CSS, JavaScript (ES modules) | No framework and no build step; import maps for three.js |
| CSS | Custom properties for light and dark themes, `:has()` tool tiles, media queries for phones, CSS animations |
| Web APIs | `localStorage` (theme, dot background, panel state), `matchMedia`, `requestAnimationFrame`, canvas capture to PNG |
| [jsDelivr](https://www.jsdelivr.com/) CDN | Serves three.js and the Draco decoder |

### Tools and hosting

| Technology | Used for |
| --- | --- |
| Python 3 (`http.server`) | Local preview server |
| Git, [GitHub](https://github.com/) and [GitHub CLI](https://cli.github.com/) | Version control and publishing |
| [GitHub Pages](https://pages.github.com/) | Hosting the live demo |
| [Claude Code](https://www.anthropic.com/claude-code) (Anthropic) | AI coding assistant used to write the build scripts and the viewer |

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
| `docs/images/` | README screenshots and my scans (personal details blurred) |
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
