# Issue toolbar exceeded Discord button limit

Adding `!sync-base` brought the issue toolbar to 27 commands. Discord accepts at most 25 buttons in one message, so the sink rejected `!toolbar` before delivery. The core now opens Status, Plan, Execution and Settings submenus, each below the limit. The numbered pages are removed. Command routing, Assignee checks and execution gates are unchanged. Regression: `test_issue_toolbar_categories_fit_discord`.
