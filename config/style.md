# Digest style (Thai only)
- Exactly 4 news items, no foundational items. Item 1 = recent story (last 30 days); items 2-4 = 2026 stories from ~1-7 months back. Themes come from ข่าวสาร 5.pdf (config/pdf5_themes.md).
- Per item: short title, year tag, 2-4 bullets with **bold** key facts/numbers, block "จุดสำคัญที่ควรจำ / Keyword", source line (name + URL + date).
- Simple, scannable. Never invent news; drop any item lacking URL+date.

## Sample materials (user-provided examples, not to be copied verbatim)
`ข่าวสาร 4.pdf`, `ข่าวสาร 5.pdf` (PopMath, "ความถนัดและทักษะทางวิศวกรรม", scanned images, no text layer; render pages with pdfplumber `to_image`). Style: numbered Thai tech news, concrete numbers (e.g. 42.5 ล้านบาท, ราง 1.067 ม.) plus numbered reasoning points on WHY (e.g. why JR Hokkaido trains fit Thai rail). Quiz questions should test that kind of reasoning.
