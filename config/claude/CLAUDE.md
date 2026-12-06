# Mandatory first step
Always pull the branch you are currently on in the repo before starting the analysis. When you make a worktree, be on the same branch as the original repo and run git pull in the worktree. Your start state is always up to date and, in a worktree, matches the repo.

# Documentation
Use the context7 documentation search engine for any integration with a third-party library. Even when you know the syntax, query the documentation to verify updates.

# LSP development
Use the appropriate LSP plugin when you work in a programming language. If the LSP plugin is not available, flag it to the user.

# Mandatory subagent policy
Never spawn an agent with a model other than sonnet or haiku. Always use the model specified in the agent file whenever present.

@RTK.md
