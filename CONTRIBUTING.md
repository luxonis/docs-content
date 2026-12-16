# Documentation Contribution Guidelines

Keep additions and updates consistent with the existing documentation. These guidelines help developers and AI agents decide where content belongs and how to write it.

## What belongs in public documentation

Include content intended for public use that helps users understand and use our devices and software. Internal workflows and team-only instructions belong in agent skills or internal GitHub documentation.

## Where content belongs

Extend the relevant existing page or section before creating a new one.

| Section | Content |
|---|---|
| **Hardware** | Mechanical design, mounting, power, connectors, interfaces, voltage levels, sensor and optical specifications, IMU, indicator lights, synchronization, strobe, calibration, operating limits, safety, and certifications. RVC2/RVC4 architecture and hardware capabilities also belong here. |
| **Software** | DepthAI functionality outside the hardware topics above, OAK API, oakctl, OS usage, AI model conversion and integration, and agents that help users work with the software. |

Device deployment placement remains open. For now, update existing deployment guides rather than creating a new entry point. If placement is unclear, ask the **documentation owner**.

## How to write a page

1. **Explain what it is and why it matters.** Describe the problem it solves and when a user would use it. Assume the reader is new to the topic.
2. **Check the surrounding documentation.** Read neighboring pages and sections before adding content. Make sure your addition fits their scope, structure, terminology, and level of detail.
3. **Show how to use it.** Examples are required. Prefer small, practical code samples or clear steps for hardware tasks.
4. **Include visual aids where useful.** Use diagrams, charts, images, GIFs, videos, or demonstrations to clarify the content and engage the reader.
5. **Then provide technical detail.** API references should support the explanation and examples, not replace them.

Write a clear **description** beneath the title: state what the page covers and what the reader can accomplish. An AI agent reading **llms.txt** should be able to identify the right page from this description.

Link to related guides and reference pages instead of duplicating their content. Where relevant, link to individual posts from the [Luxonis Blog on Discuss](https://discuss.luxonis.com/t/blog) for supporting explanations and demonstrations.

## Images and videos

- Store images in **`assets/static/images`**. Do not link images from another site; `npm run validate` fails on them. Images from Luxonis GitHub repositories (`raw.githubusercontent.com/luxonis/...`) may stay linked so they follow their source.
- Use **WebP (`.webp`)** for static images. Convert the image; renaming a PNG or JPEG to `.webp` does not change its type, and `npm run validate` fails on it.
- Some diagrams are stored as **`.excalidraw.png` or `.drawio.png`** to retain editable source data. Edit them with the corresponding Excalidraw or draw.io extension in Visual Studio Code, or open them in the respective web editor. **Keep these files as `.png`**; converting them to another image format removes their editable source data.
- Convert GIFs to **animated WebP** and keep each **under 10 MB** to limit documentation repository growth.
- Prefer hosting videos on the **Luxonis YouTube channel** and linking or embedding them in the documentation. Coordinate uploads with the channel owner.

## Versions

Documentation targets the **latest version**; there is no version-selection dropdown. When useful, state the minimum version required for a new feature, for example: “Available from DepthAI X.Y.Z.” Identify RVC platform support where relevant.

---
