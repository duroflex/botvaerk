# Low-fi wireframe template

Plain text, one block per screen. Structure and content order only: no colour, font or pixel values. Name components from the design system.

```text
Screen: <name>            State: <first use | empty | loading | error | normal>
+--------------------------------------+
| [AppBar] title                       |
| [Heading] what this screen is for    |
| [Text] one short sentence            |
| [Field] label ........ hint/error    |
| [Button primary] main action         |
| [Button secondary] other action      |
+--------------------------------------+
Notes: where the user goes next; wording for errors; what data is shown and why.
```

Rules:
- One primary action per screen.
- Use component names that exist in the design system; if none fits, note a request to the design system.
- Draw the key states, not only the happy path.
