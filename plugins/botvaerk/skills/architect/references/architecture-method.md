# Architecture method (follows the TOGAF® Standard, 10th Edition, tailored)

Read `.botvaerk/profile.md` first; it overrides defaults here. The template for the document is [architecture-definition-template.md](architecture-definition-template.md).

The TOGAF® Standard is The Open Group's method for describing an architecture and planning changes to it. Botværk follows the 10th Edition, tailored to small products.

## Words we use
- **Deliverable**: a document that is agreed and approved. It contains artifacts.
- **Artifact**: one piece of it. A **catalog** is a list, a **matrix** shows relations, a **diagram** is a picture. Artifacts show building blocks.
- **Architecture building block (ABB)**: what is needed, with no product named.
- **Solution building block (SBB)**: the product or code that does it, with its real name.
- **Baseline**: how it is today. **Target**: where we go. **Transition**: a stable step in between. **Gap**: the difference.
- **Stakeholder**: someone with an interest. **Concern**: what they need to know. **View**: the part of the description that answers it. **Viewpoint**: the recipe for that kind of view. No concern, no view.

## Four domains
| Domain | Answers |
|---|---|
| Business | who does what, and why |
| Data | what information exists, where it lives, who touches it |
| Application | which applications and parts exist and how they talk |
| Technology | what it all runs on, and where |

Data and application together are called information systems.

## The method cycle (ADM) on Botværk's stages
ADM is the Architecture Development Method, the standard's cycle of phases.

| ADM phase | In Botværk |
|---|---|
| Preliminary | the profile and the principles, set up once |
| A: vision | New into Ready |
| B business, C data and application, D technology (each: baseline, target, gap analysis) | Ready |
| E and F: work packages, order, transitions | Ready, tracked as issues |
| G: governance | review in Build and Validate, then Deliver |
| H: change management | Operate; findings go back to New |
| Requirements management | all the time |

Work one slice at a time, just enough and just in time. This is not a waterfall, and not every phase runs every time.

## Which document when
| Situation | Document |
|---|---|
| One decision | an ADR ([adr-template.md](adr-template.md)) |
| New product, new or removed building block, or the owner asks "show me the architecture" | create or update the Architecture Definition Document |
| Bug fix, version bump | nothing |

The document lives at `docs/architecture/architecture-definition.md`.

The toolkit check `build.architecture-document` can guard it. A project opts in under `params` in `.botvaerk/config.json`:
`"build.architecture-document": {"document": "docs/architecture/architecture-definition.md", "component_paths": ["deploy/apps/*/Chart.yaml", "docker/*/Dockerfile"]}`.
It fails when a numbered section of the template is missing or empty, and when a pull request adds, deletes or renames a file that matches `component_paths` without changing the document. Without `component_paths` only the sections are checked. A pattern that matches no file in the repo is named as a warning. Put patterns for places that have no component yet in `planned_paths`: they count like `component_paths`, without that warning.

## Rules for writing
- The front shows status, version, date and approver.
- Read the baseline from the shipped code and config, never from plans or memory. Say in the document that you did.
- Planned things appear only as target.
- Every SBB has a plain name and its real name.
- Every element in a diagram is in a catalog. Every data entity, application, interface and technology in a catalog is in a diagram.
- Every requirement has a number and a status: met, not met or not measured.
- Every gap ends as kept, changed, new or removed, on purpose. It points to an issue or an owner decision.
- Link owner decisions. Do not decide them again.
- List open decisions as open.
- The standard does not require a diagram notation. Default: labelled boxes and labelled arrows. A formal notation is a tool choice for the owner.
- Reader first: open each section with one plain sentence.

## Tailoring: left out by default
| Left out | Why |
|---|---|
| Separate Architecture Vision, Architecture Requirements Specification and Architecture Roadmap | folded into the one document: sections 1, 8 and 9 |
| Formal request for and statement of architecture work | the issue says what is asked and agreed |
| Architecture contracts | one owner; review and checks govern the work |
| Communications plan | the owner reads the document and the issues |
| Capability assessment | too big for one product |
| Organisation catalogs | no organisation to map |
| Enterprise continuum classification, separate repository products | one owner and one product; Git, the ADR folder and issues do those jobs |

A project records any other omission in its document.

## Source and trademark
TOGAF is a registered trademark of The Open Group in the United States and other countries.

These files are Botværk's own wording, not official documentation. Botværk claims no certification and no conformance. Read the source at The Open Group: [Architecture Content, contents](https://pubs.opengroup.org/togaf-standard/architecture-content/index.html), [core concepts](https://pubs.opengroup.org/togaf-standard/introduction/chap03.html) and [the pocket guide, chapter 7](https://pubs.opengroup.org/pocket-guides/togaf-pocket-guide/main/chap07.html). Commercial use of the standard itself has [its own licence](https://www.opengroup.org/licensing-commercial-and-non-commercial), which each project checks.
