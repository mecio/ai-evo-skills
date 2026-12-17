# Issue toolbar exceeded Discord button limit

Adding `!sync-base` brought the issue toolbar to 27 commands. Discord accepts at most 25 buttons in one message, so the sink rejected `!toolbar` before delivery. The core now displays 24 commands and one navigation button per page. The second page contains the remainder and a Previous button. Command routing, Assignee checks and execution gates are unchanged. Regression: `test_issue_toolbar_pages_fit_discord_and_include_sync_base`.
