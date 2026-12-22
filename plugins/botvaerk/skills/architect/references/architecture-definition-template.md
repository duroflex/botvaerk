# Architecture Definition Document template

For `docs/architecture/architecture-definition.md`. It follows the TOGAF® Standard, 10th Edition, tailored. Rules and words: [architecture-method.md](architecture-method.md). Open each section with one plain sentence. If there is no baseline yet, write "none yet".

```markdown
# Architecture Definition: <product>

## Document control
| Status | Version | Date | Approver |
|---|---|---|---|
| draft / approved | 0.1 | YYYY-MM-DD | <the owner> |

Baseline read from: <code and config paths, commit>.

## 1. Scope and vision
**Problem:** <what hurts, for whom>
**Goals:** <what will be true>

| Stakeholder | Concern | Answered in section |
|---|---|---|

**Constraints:** <what we cannot change>
**Assumptions:** <what we believe but have not checked>
**Solution concept diagram:** one picture of the idea, as `[box] -- label --> [box]`.

## 2. Principles
| Name | Statement | Rationale | Implications |
|---|---|---|---|

## 3. Business architecture
Who does what; baseline first, then what changes in the target.

**Actor and role catalog**

| Actor | Role | Goal |
|---|---|---|

**Service and function catalog**

| Service | Function | Used by |
|---|---|---|

**Process flow diagram:** the main flow from trigger to result.

**Changes in the target:** <list, or none>

## 4. Data architecture
What information we hold; baseline first, then what changes in the target.

**Data entity and component catalog**

| Data entity | Data component (where it lives) | Personal data | Retention |
|---|---|---|---|

**Data dissemination diagram:** every data entity above, inside the place it lives, with labelled arrows for where it is sent.

**Application / data matrix** (C create, R read, U update, D delete)

| Application | <entity> | <entity> |
|---|---|---|

**Changes in the target:** <list, or none>

## 5. Application architecture
Which applications exist and how they talk; baseline first, then what changes in the target.

**Application portfolio catalog**

| Plain name | Real name | What it does |
|---|---|---|

**Interface catalog**

| From | To | Data | Protocol |
|---|---|---|---|

**Application communication diagram:** every application and interface above, labelled.

**Application / function matrix**

| Application | <function> | <function> |
|---|---|---|

**Changes in the target:** <list, or none>

## 6. Technology architecture
What it runs on and where; baseline first, then what changes in the target.

**Technology portfolio catalog**

| Plain name | Real name | Version |
|---|---|---|

**Environments and locations diagram:** each environment, where it is, which technology it has, and what runs there.

**Application / technology matrix**

| Application | <technology> | <technology> |
|---|---|---|

**Changes in the target:** <list, or none>

## 7. Building blocks and gap analysis
One row per building block; add rows for new and removed ones.

| ABB (need) | Baseline SBB | Target SBB | Gap: kept / changed / new / removed | Work package, issue or decision |
|---|---|---|---|---|
| <need> | <real name> | <real name> | kept | |
| New: <need> | none | <real name> | new | |
| Removed: <need> | <real name> | none | removed | |

## 8. Requirements
What the architecture must meet, in numbers that can be checked.

| Id | Measurable requirement | How measured | Status: met / not met / not measured |
|---|---|---|---|
| R1 | | | not measured |

## 9. Roadmap
The stable steps from baseline to target.

| Transition architecture | What works after it |
|---|---|

| Work package | Issue | Value | Depends on |
|---|---|---|---|

## 10. Governance
How this stays true.

- **Decisions:** <link to the ADR index>
- **Deviations:** <where the shipped product differs, or none>
- **Risks:** <risk, effect, what we do>
- **Open decisions:** <question, who decides, issue>
- **Impact:** <what else must change: docs, operations, cost>
- **Review when:** <trigger or date>

## 11. Tailoring
What we left out and why, beyond or instead of the defaults in the method.

| Left out | Why |
|---|---|
```
