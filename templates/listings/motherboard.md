# Motherboard listing checklist

Source: `pc-resale-inventory/docs/listing-templates/motherboard.md`.

Title pattern: `{{brand}} {{model}} {{chipset}} Motherboard — {{condition_label}}`.

State the known BIOS version and CPU-support limitation when relevant; do not
guess it. Inspect socket pins, slots, ports, headers, and the I/O shield. Any
boot or stress-test statement must identify what was actually tested.

```text
SPECS
- Brand: {{brand}}
- Model: {{model}}
- Chipset: {{chipset}}
- Socket: {{socket}}
- Form factor: {{form_factor}}
- BIOS version: {{bios_version}}
- I/O shield included: {{io_shield_included}}
```
