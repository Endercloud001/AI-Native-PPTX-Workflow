# Version 1.0 (read-only)

Matching CLI and dependencies are frozen at Git commit
`8c08936eebcc9860e7bf0c8a60214e7d494a9db1`. Restore that revision in a
separate checkout to inspect a matching historical snapshot. Never use a
historical QA result for current delivery. Preview migration with
`scripts/migrate_deck.py`. Write operations require the matching 1.1 tools
and a verified `contracts/v1.1/release.json` from #37.
