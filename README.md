# jebskills

My working tooling, shared as is. Nothing here is a product. It is what I actually run day to day on a one person BI team, copied out of the repository it was built in, with an honest account of what it takes to run it somewhere else.

## What is here

`desk/` holds `/desk`, a foreman skill. It plans the day's work, prints prompt blocks I paste into fresh terminal sessions, checks what those sessions return by trying to disprove it against data, and prints an open screen in the morning and a close screen at the end. It never builds anything itself. The building is done by separate sessions it hands prompts to.

Seven Python modules do the computing, `threads`, `seen`, `store`, `feeds`, `screen`, `dispatch` and `impact`, and a markdown skill file tells the agent how to drive them. There are 247 tests, all of which pass in the repository this came out of and 216 of which pass here. The gap is not a defect, it is the missing dependencies showing themselves, and `desk/PORTING.md` accounts for every one.

`desk/README.md` is the user guide. Read that first if you want to know what the thing does.

`desk/PORTING.md` is the one to read if you want to run it. The code was written against my repository layout, my Azure DevOps org, my SQL Server catalog and my Windows machine, and it was not made generic when it was copied here. Porting is a list of concrete named things you would have to change or accept the loss of, and that file names all of them, module and line, with what breaks and whether it matters.

`desk/DESIGN.md`, `desk/PLAN.md` and `desk/Build-Record.md` are the spec, the build plan and the record of what was decided and what was left unfixed. They are here because the reasoning behind a design is usually worth more than the code.

## Who it is for

Anyone running several parallel agent sessions against one codebase and losing track of what is out, what came back and whether any of it is true. The shape of the answer may be useful even if none of the plumbing is.

## The honest caveat

This is one person's tooling. It carries my house constraints, my server names and my habits in its text. The modules are well tested and the skill text has been walked but never run end to end. Take the ideas freely; expect to do work before the code runs for you.
