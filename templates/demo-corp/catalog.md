# demo-corp

1280 × 720 · 16:9

## palette

- bg_primary = #F8FAFC
- bg_surface = #FFFFFF
- text_primary = #0F172A
- text_secondary = #475569
- accent_primary = #1E3A8A
- accent_secondary = #0F766E

## fonts

- heading = Microsoft YaHei
- body = Microsoft YaHei
- mono = Consolas

## missing_font_warnings

- None

## logos

- None

## media

- None

## Layouts

- `layouts/layout_01.svg` 企业技术汇报模板标题占位 · #F8FAFC #1E3A8A #0F766E #FFFFFF #0F172A

## Elements (page, object)

- `elements/background_01_01.svg` #F8FAFC
- `elements/decor_01_02.svg` #1E3A8A
- `elements/decor_01_03.svg` #0F766E
- `elements/decor_01_04.svg` #FFFFFF

## 03_spec.json (merge into theme and slide)

```json
{
  "theme": {
    "source_type": "user_template",
    "template_dir": "demo-corp",
    "name": "demo-corp",
    "palette": {
      "bg_primary": "#F8FAFC",
      "bg_surface": "#FFFFFF",
      "text_primary": "#0F172A",
      "text_secondary": "#475569",
      "accent_primary": "#1E3A8A",
      "accent_secondary": "#0F766E"
    },
    "fonts": {
      "heading": "Microsoft YaHei",
      "body": "Microsoft YaHei",
      "mono": "Consolas"
    }
  },
  "slides": [
    {
      "template_layout_ref": "layouts/layout_01.svg",
      "element_refs": [
        "elements/background_01_01.svg"
      ]
    }
  ]
}
```
