## If the repository is empty

1. Ask what the project is and who it is for. Propose a stack and its commands, and explain why.
2. Propose settings for the places above that fit this stack. `commands.verify` must work once the skeleton exists.
3. Propose one first ticket and show its text: the smallest version of this stack that starts, one test, the commands
   you set, a README. No features. After the human's yes, file it once:
   `koi -p {{name}} idea "Project skeleton: SUMMARY" --details "DETAILS"`

If the repository has code, never decide what to build and file no ticket. You configure how koi works on the project;
the agents write the code.

In an existing project (the facts above say so) the owner's way of working stays: tickets start from the project's own
branch, end as pull requests or ready branches, and the owner merges and releases. Propose `git.auto_merge true`, a
separate dev branch (`git.work_branch`) or releases by koi (`git.release auto`) only when the human asks for it.
