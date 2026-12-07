# Cartographer demo GIF for the README.
# Render with VHS (https://github.com/charmbracelet/vhs) from the repository root:
#   vhs assets/demo.tape
# Needs network access the first time (it clones psf/requests into /tmp).

Output assets/demo.gif

Set Shell "bash"
Set FontSize 15
Set Width 1200
Set Height 720
Set Padding 20
Set TypingSpeed 35ms
Set Theme "Catppuccin Mocha"

Hide
Type "export S=$PWD && rm -rf /tmp/cg-demo && git clone -q --depth 1 https://github.com/psf/requests /tmp/cg-demo && cd /tmp/cg-demo && clear"
Enter
Sleep 6s
Show

Type "# Where does retry/timeout handling live? Ask in plain words:"
Enter
Sleep 500ms
Type "python3 $S/scripts/map_workspace.py --query 'retry timeout adapter' --top 2"
Enter
Sleep 5s

Type "clear"
Enter
Type "# Read only the 21 lines that matter, not the 748-line file:"
Enter
Sleep 500ms
Type "python3 $S/scripts/surgical_read.py --file src/requests/adapters.py --symbol HTTPAdapter.__init__ --context 0"
Enter
Sleep 4s

Type "clear"
Enter
Type "# Who breaks if I change it?"
Enter
Sleep 500ms
Type "python3 $S/scripts/map_workspace.py --impact src/requests/adapters.py"
Enter
Sleep 4s

Type "# ≈1,370 tokens instead of ≈7,000 for the whole file."
Enter
Sleep 3s
