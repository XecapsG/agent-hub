# Signing in and what it protects

The Hub talks to AIs that change files and start programs. Whoever is signed in can do what you can do on this server. Version one is for one person.

`sign_in` in `config/hub.json` names who checks the login. Without it the Hub does not start:

- **`device`** (default of `config/example.json`): the Hub itself. Each browser signs in once and is remembered. This page is about it.
- **`tailscale`**: Tailscale Serve names the person in a header, and `owners` says who may come in. This is safe only when Tailscale Serve, and nothing else, passes
  requests to the UNIX socket, because it sets this header itself. Behind any other proxy a stranger writes it and is in. `--tcp` does not work with it.

## Signing in

1. In a terminal on the server: `bin/hub login`. It prints a link and a short code, good for ten minutes and once. An interactive terminal also shows a QR code for links up to 106 bytes. A new one ends the one before.
2. Open the link and press the button. Opening alone does nothing, so the preview of a chat program does not use the link up.
3. For more devices: Settings → Access → Devices → Add a device on a device that is signed in shows the link and short code, plus a QR code if the link fits.

The browser then keeps a random key of 256 bits in a cookie that no script can read. The database holds only its hash, the name of the device and when it was first
and last used. The Hub takes no fingerprint of the computer: another browser, or one whose data was cleared, is a new device. A device stays until you remove it. The
browser itself forgets the key after 400 days without a visit.

## A computer is lost

On another device: Settings → Access → Devices → Remove. Confirm with **Click again** within four seconds. Check that the device disappears from the list. Without another device: `bin/hub login --list`, then `bin/hub login --remove ID` or `bin/hub login --remove all`. The device
is out with its next request, and its open connections are cut at once (from the terminal within about three seconds). Pictures that the browser had stored, and
drafts, stay on the lost computer.

**If somebody else may have used it, removing it is only the first step.** Through the AIs he could do whatever your account can, so the whole account counts as
taken over. Run `bin/hub login --remove all`, because he may have added a device of his own. Stop the AIs and the Hub. Look for what does not belong there:
`~/.ssh/authorized_keys`, `crontab -l`, `systemctl --user list-unit-files`, shell profiles such as `~/.bashrc`, the latest changes in your projects. Then change what the
account could read: SSH keys, tokens for Git and the cloud, API keys, the sign-ins of the AIs. When in doubt, set the account up anew.

## Ways to reach the Hub

`address` is the address as your browser shows it. Requests for any other name are refused, and so are pages of other websites. The Hub never listens on the network
itself, and it does not start with a plain `http://` address for another computer.

**Only on this server, or through SSH.** `"address": "http://127.0.0.1:8190"`, then `bin/hub serve`. From another computer:
`ssh -L 8190:127.0.0.1:8190 you@server`, and open the same address there. The port has to be the same on both sides.

**Tailscale Serve.** `"address": "https://box.example.ts.net:8443"`, `bin/hub serve`, and once
`sudo tailscale serve --bg --https=8443 unix:$HOME/.local/run/agents-hub/hub.sock`. (`agents` is `slug` in the settings.)

**Another proxy with HTTPS on the same server.** A proxy that runs as root or as you can use the UNIX socket above. For one with an account of its own
start `bin/hub serve --tcp 127.0.0.1:8190`. The proxy has to pass the name on and say that it speaks HTTPS. Caddy does so by itself:
`caddy reverse-proxy --from hub.example.com --to 127.0.0.1:8190`. nginx needs, inside a `server` block with a certificate:

    location / {
        proxy_pass http://127.0.0.1:8190;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_buffering off;
        proxy_read_timeout 1h;
        client_max_body_size 0;
    }

Set `X-Forwarded-Proto: https` only in the block for HTTPS, and let plain HTTP lead there. Headers that name a person never sign anybody in.

Two servers at the same address, for example by a tunnel to one and then to the other, do not overwrite each other's key: the name of the cookie ends with a random id
of the installation. The browser still sends both keys to either server.

## Files and MCP servers on the page

The page Files shows files of the projects that the settings name, read only (`hub/files.py`). It lists what Git names. `hub/shut.py` leaves out keys, `.env`, databases,
logs, mail, records of chats, private folders and what `config/stand-in.json` closes, on the page Git as well. A file with a private key is not shown. In other files
what looks like a key of a known service, a Bearer token, a password in an address or the value of `accessToken`, `refreshToken` and the like is covered. A password without such a form is shown to you like any other word. A
project whose Git folder lies elsewhere shows nothing, and neither do projects in `claude_only`.

The page MCP tools (`hub/mcp.py`) shows what the Claude chats of the Hub report, and names and kinds from the `.mcp.json` of each project. No settings file of a person or
a program is opened, so there is no list for Codex.

## What is protected against whom

| Who | What they try | What stands against it |
|---|---|---|
| Somebody on the network | guess a key or a code | 256 bits; a code has 60 bits and ten minutes, in which a server can answer about a million tries (2^20) |
| Somebody who read a part of the code | try the rest | with its first eight characters he has five tries, then the code ends. A code that was seen in part counts as seen: make a new one |
| Somebody on the network | lock you out by guessing | wrong codes make nobody wait, and to end a code he has to hit its first eight characters (2^40). `bin/hub login` makes a new one at any time |
| The same | hold connections open | at most 200 without a key, the oldest gives way; one minute for the whole request |
| Another website | act in your name, embed the Hub, come in by a name of its own that leads to 127.0.0.1 | exact Host and Origin, a header of our own, SameSite=Strict, no frames |
| Reader of logs or history | find the link | the code stands behind `#`, is not sent by opening the page, and leaves the address at once |
| Finder of a database copy | sign in with it | only hashes. The daily copies hold no devices, so after putting one back every device signs in again |
| Another user of this server | open 127.0.0.1 | sees the sign-in page |

## What is not protected

- **Your account and root on the server.** Whoever has them can read the database and make a link.
- **A browser with malware or a stranger at your open computer.** They have what you have. Lock the screen.
- **Plain `http://127.0.0.1` beside other programs.** Cookies do not know ports: every web server that your browser opens on 127.0.0.1 gets the key, also one of
  another user or of an AI's test page. Another user could also take the port while the Hub is not running. On a shared server use HTTPS and the UNIX socket.
- **A flood of requests.** The Hub does not count tries, since that would let a stranger shut you out. So it can be kept busy, and a steady flood of connections can keep you out too, first on a slow line. It ends with the flood. Do not put it on the open internet without need; a private network is better.
