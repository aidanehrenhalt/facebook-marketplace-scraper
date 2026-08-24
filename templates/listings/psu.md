# Power-supply listing checklist

Source: `pc-resale-inventory/docs/listing-templates/psu.md`.

Title pattern: `{{brand}} {{model}} {{wattage}}W {{efficiency_rating}} {{modularity}} PSU — {{condition_label}}`

Before saying a PSU is tested, record either its actual bench-load result or an explicit tester-only result. A PSU tester result alone must not be represented as a load test.

```text
CONDITION
Condition: {{condition_label}}.
Inspect connectors/cables for damage or scorching, the housing for burn marks,
the fan for damage, and visible capacitors for swelling/leaks.

VERIFICATION
{{verification}}

SPECS
- Brand: {{brand}}
- Model: {{model}}
- Wattage: {{wattage}} W
- Efficiency rating: {{efficiency_rating}}
- Modularity: {{modularity}}
- Form factor: {{form_factor}}

WHAT'S INCLUDED
{{included_items}} (for modular units, list the exact cable set when known.)
```
