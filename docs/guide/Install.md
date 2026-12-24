# Install

ClipWrench is not in the Snap Store yet, so for now you build it yourself. It takes a few minutes.

You need a 64-bit PC (amd64), Linux with `snapd`, and about 10 GB of free disk space while building.

    sudo snap install snapcraft --classic
    git clone https://github.com/kz6fittycent/clipwrench
    cd clipwrench
    snapcraft pack
    sudo snap install --dangerous ./clipwrench_*.snap

`--dangerous` only means that the file did not come from the Store. The snap is still strictly confined.

Snapcraft may offer to set up LXD, which it builds in. Say yes.

## Check it

    clipwrench doctor

It lists which video encoders work on your computer. One "works" line is enough. NVIDIA cards need driver 570 or newer;
without one, your processor does the encoding, which is slower.

## Update or remove

To update, run `git pull`, then the last two commands of the first block again. To remove it: `sudo snap remove
clipwrench`. Your videos stay.
