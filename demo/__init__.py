"""The whole Hub with invented data: `bin/hub demo`.

It runs the real server, page, database code and chat of this repository in a folder made for this one run. What differs is
prepared before any other module is loaded, each in one place:

- __main__.py: a home folder of its own, so that everything built from the home folder points there.
- guard.py: refuses every way out of that folder, the code and Python: files, programs, connections, databases.
- clock.py: the time of the story, in the server and in the page.
- config/: the workspaces and settings of the demo. The settings of this server are not read.
- outside.py: the few functions that would ask another program, each with what they answer instead.
- content.py: the story. build.py: the records it is made of.
- stage.py: what happens while somebody looks. No AI is asked, and nothing leaves this computer.
- web.py: the server on 127.0.0.1, without login.
"""
