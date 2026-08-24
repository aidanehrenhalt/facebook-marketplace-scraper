# RAM listing checklist

Source: `pc-resale-inventory/docs/listing-templates/ram.md`.

Title pattern: `{{brand}} {{model}} {{kit_total_capacity_gb}}GB {{ram_type}}-{{speed_mts}} — {{condition_label}}`.

Only claim rated-speed operation after confirming XMP/EXPO at the stated speed; a boot at JEDEC defaults is not that proof. Record actual MemTest86 results when available.

```text
SPECS
- Brand: {{brand}}
- Model: {{model}}
- Type: {{ram_type}}
- Speed: {{ram_type}}-{{speed_mts}}
- CAS latency: {{cas_latency}}
- Capacity per stick: {{capacity_per_stick_gb}} GB
- Configuration: {{configuration}}
- Kit total capacity: {{kit_total_capacity_gb}} GB
```
