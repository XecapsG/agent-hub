"""The two colours that a wallpaper gives to the panels over it. tools/backgrounds.py and hub/wallpapers.py both use this."""
import colorsys

MUTED = "#9ba3b0"  # Small grey text of the page.
LINEAR = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in (n/255 for n in range(256))]


def luminance(colour):
    return sum(weight*LINEAR[round(c*255)] for weight, c in zip((.2126, .7152, .0722), colour))


def contrast(one, two):
    low, high = sorted((luminance(one), luminance(two)))
    return (high+.05)/(low+.05)


def palette(raw, own=None):
    """The hue that fills the picture as a deep surface, and the strongest bright hue as the glow. `raw` is a small copy of it, RGB."""
    fill, shine = [0]*36, [0]*36
    vivid = 0
    for n in range(0, len(raw), 3):
        hue, sat, value = colorsys.rgb_to_hsv(*(c/255 for c in raw[n:n+3]))
        spot = int(hue*36) % 36
        # Near black says little about the colour, and pale skin is no accent.
        fill[spot] += sat*value
        shine[spot] += sat**2.5*value**3
        vivid += sat
    smooth = lambda bins: [bins[n-1]/2+bins[n]+bins[(n+1) % 36]/2 for n in range(36)]
    fill, shine = smooth(fill), smooth(shine)
    main = max(range(36), key=fill.__getitem__)
    # An accent of another hue is worth more than a brighter shade of the same one.
    accent = max(range(36), key=lambda n: shine[n]*(1 if min(abs(n-main), 36-abs(n-main)) > 3 else .2))
    grey = tuple(int(MUTED[n:n+2], 16)/255 for n in (1, 3, 5))
    light = .13
    while contrast(surface := colorsys.hls_to_rgb((main+.5)/36, light, min(.5, .2+vivid*1.5/len(raw))), grey) < 6:
        light -= .005
    if own:
        surface = tuple(int(own[n:n+2], 16)/255 for n in (1, 3, 5))
    light = .58
    while contrast(glow := colorsys.hls_to_rgb((accent+.5)/36, light, .9), surface) < 6:
        light += .01
    return {name: "#"+"".join(f"{round(c*255):02x}" for c in colour) for name, colour in (("surface", surface), ("glow", glow))}
