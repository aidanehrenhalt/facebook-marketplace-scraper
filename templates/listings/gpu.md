# GPU listing checklist

Source: `pc-resale-inventory/docs/listing-templates/gpu.md`.

Title pattern: `{{brand}} {{chipset}} {{vram_gb}}GB GPU — {{condition_label}}`.

Before claiming a card is tested, record the actual OCCT 3D Adaptive Extreme
duration, error/artifact result, temperature, and observed clock. Inspect and
photograph power connectors, fans, PCB/backplate, and display outputs.

```text
SPECS
- Brand/AIB: {{brand}}
- Chipset: {{chipset}}
- VRAM: {{vram_gb}} GB
- Variant: {{variant}}
- Outputs: {{display_outputs}}
- Power connectors required: {{power_connectors_required}}
```
