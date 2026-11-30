MC HELPER - Minecraft 1.21.1 + Fabric through Firefox
=====================================================

Everything this program downloads (the game, Java, mods) and your Microsoft
sign-in goes through Firefox, so it uses your Firefox VPN extension.

ONE-TIME SETUP
--------------
1. Python (portable, no admin):
   In Firefox, go to https://www.python.org/downloads/windows/ and download
   "Windows embeddable package (64-bit)" for Python 3.12.
   Unzip it into the "python" folder here, so that python\python.exe exists.
   (If Python is already installed on this PC you can skip this.)

2. The Firefox extension:
   - Signed copy (stays installed): open the signed .xpi file in Firefox.
   - Or for now: go to about:debugging#/runtime/this-firefox,
     click "Load Temporary Add-on..." and pick extension\manifest.json
     (temporary add-ons disappear when Firefox restarts).

EVERY TIME
----------
1. Open Firefox with your VPN on.
2. Double-click start.bat and leave its black window open.
   The MC Helper page opens at http://localhost:7878
3. First time only: type your Microsoft account email and click Sign in.
   Sign in on the Microsoft tab that opens. If the page doesn't update by
   itself, copy the address of the page you end up on and paste it into the
   box on the MC Helper page.
4. Click Play. The first time it downloads about 1 GB through Firefox, so it
   takes a while. Keep Firefox open until the game starts.

MODS
----
Search, install, remove and "Update all" on the same page. Mods are kept in
game\mods. Jars you put there yourself also show up.

GOOD TO KNOW
------------
- Singleplayer works. Multiplayer only works if your normal connection can
  reach the server: the running game doesn't go through Firefox.
- Your sign-in is good for a while; if it says "Sign-in expired", sign in again.
- Memory: edit config.json (created after first sign-in), e.g. "memory": "6G".
- Everything lives in this folder. Delete the folder to remove it all.
- Uses PortableMC 4.4.1 (GPL-3.0, app\portablemc\LICENSE) for sign-in and launching.
