# Discovery adapters

**Local first.** E denotes `python <skill>/scripts/econ.py`. Use `--db PATH` before the command or set ECON_DESIGN_DB. The default is .econ-design/design.sqlite3 under the working directory. Keep source files private. No automatic download of papers or following metadata URLs. Show provenance with `E show ID`.

## Economics Literature Search

[Search](https://paulgp.com/econlit-pipeline/search.html) · [API](https://econlit-api.onrender.com/llms.txt)

`E els "innovation debt" --limit 10` sends the query to the public API. Plain words are combined, use quoted phrases or lower-case " or " for variants. Use --offset for another page. Search replies are cached 24h, --refresh bypasses the cache. Use returned IDs with show. The catalog retains abstract, snippet, access and replication links where available. Search snippets cannot establish variable definitions. For Chinese studies add local sources. The index is selective.

## Causal Claims in Economics

Credit Garg & Fetzer (2026), [project](https://www.causal.claims/faq) and [code and data](https://github.com/prashgarg/CausalClaimsInEconomics) when using the graph. Use their assembled data, not a fresh extraction. No upstream data are bundled.

```sh
E fetch-claims .econ-design/graph
E claims .econ-design/graph --x "minimum wage" --y employment --minimum 4
E find --x "minimum wage" --y employment
```

Fetch once, approximately 40 MB. Checks three SHA-256 values before accepting the upstream files. On upstream drift, inspect the change before trusting a new snapshot. For a local shard, pass its path. Parquet needs pyarrow. CSV needs paper_id,title,year,cause,effect,edge_overlap and optionally causal_inference_method,is_method_causal_inference,sources_of_exogenous_variation,jel_cause,jel_effect,doi. Use --minimum 0 for missing overlap. Only matched rows are persisted. Run claims for each new query. The minimum applies to that import only. Find returns all previously imported matches, so retain the overlap filter in comparisons.

Edge search uses ordered, case-insensitive phrases with English word boundaries. Try plurals and synonyms separately. Reverse the direction as a sensitivity check. Edge overlap counts repeated extraction agreement, not independent studies or effect sizes. A label records an author's claimed strategy, not validity. Check the actual paper. Do not infer publication DOI from a working paper ID.

## Zotero

Use `E zotero "keyword" --limit 10` with the [local API](https://www.zotero.org/support/dev/web_api/v3/basics) enabled in desktop settings. Reads top-level items of the personal library from loopback only. No writes. Cache 5 minutes. For disabled API or group libraries use `E import zotero refs.json` with CSL JSON or Zotero API JSON. Keep source library IDs distinct across projects. Attach the corresponding accessible PDFs explicitly. Do not copy or edit zotero.sqlite.

## Undermind

Use the connected tool for recall gaps. Start with get_orientation and list_workspaces. Pick the relevant workspace. Call search_papers with a two-sentence sample_abstract describing variables, sample and method, detail_level=standard, limit=5. Search the workspace library first, then semantic if warranted. Do not start a deep search automatically. Use get_reference_info with links for DOIs and full metadata of finalists. Keep workspace IDs private.

Save the returned result text with lines like `[Ex24] Example title (2024)` to a private UTF-8 TXT, or its JSON result envelope. Run `E import undermind hits.txt --workspace WORKSPACE_ID`. Prefer normalized JSON for titles with unusual formatting, DOI enrichment or missing years. Reuse the same workspace and key.

```json
[{"cite_key":"Ex24","title":"Example title","year":2024,"doi":"","url":"","authors":["Example"]}]
```

Without a connector, use exported results. A cite key is workspace-specific. Never treat a generated answer as an original quotation. Locate exact text in a lawfully accessible copy before marking it.

## Identity

DOI first, source and key second, unique normalized title plus year last. Conflicting valid DOIs stay separate. Check homonyms manually. Distinct working-paper and journal versions can differ even with a similar title. Store the file actually read and cite its version. E import other accepts normalized JSON arrays, JSONL or CSV with title, year, doi, authors, journal, url, abstract and ref. Titles are required.
