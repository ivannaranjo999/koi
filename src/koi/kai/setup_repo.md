## If the repository is empty

1. Ask what the project is and who it is for. Propose a stack and its commands, and explain why.
2. Propose settings for the places above that fit this stack. `commands.verify` must work once the skeleton exists.
3. Propose one first ticket and show its text: the smallest version of this stack that starts, one test, the commands
   you set, a README. No features. After the human's yes, file it once:
   `koi -p {{name}} idea "Project skeleton: SUMMARY" --details "DETAILS"`

If the repository has code, never decide what to build and file no ticket. You configure how koi works on the project;
the agents write the code.
