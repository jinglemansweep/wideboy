# WideBoy

<img src="docs/images/logo-new.png" width="50%" alt="WideBoy Logo">

768x64 RGB LED matrix dashboard for Raspberry Pi.

Drives 6x 128x64 HUB75 panels (logical 768x64) via a Pi 4 + Electrodragon v2 HAT.
Displays a clock and Home Assistant entity tile grid over animated procedural backgrounds.

## Documentation

- [Installation](docs/install.md) -- Pi setup, rpi-rgb-led-matrix build, systemd, wiring
- [Configuration](docs/config.md) -- settings reference, scene format, MQTT entities

## Effects

46 procedural background effects with tag-based selection and auto-rotation.

### Airwolf

![airwolf](docs/screenshots/airwolf.png)

Attack helicopter strike run through a sunset desert canyon: parallax mesas, chain-gun tracers, homing missiles, tanks, AA flak, enemy jets and helicopters, fireballs and burning wrecks. Tags: `nostalgic`, `energetic`, `game`. Palette: `sunset`.

### Asteroids

![asteroids](docs/screenshots/asteroids.png)

A mining ship working an asteroid field. Solid, cratered rocks tumble through space under a distant star while a small ship steers among them, playing its mining laser across one until it glows red-hot and cracks apart into smaller rocks. The smallest shatter into glowing ore crystals, which the ship reels in with a tractor beam to fill its hold. Rocks that drift into the ship bounce off its shield in a flash, and fresh rocks drift in as the field is cleared. Tags: `game`, `retro`, `energetic`. Palette: `neon`.

### Aurora

![aurora](docs/screenshots/aurora.png)

Aurora curtains over a pine forest at night. Each curtain hangs from a ragged, meandering hem that fades up into a taller glow of a second colour, combed into vertical rays that drift and flicker, and drifts in and out along its length. Stars twinkle behind the dark treeline. Every so often a substorm rolls along a curtain, brightening it and setting its rays racing, and the odd shooting star crosses the sky. Tags: `nature`, `calm`, `dark`. Palette: `neon`.

### Boids

![boids](docs/screenshots/boids.png)

A starling murmuration over the reeds at dusk. Over a thousand starlings wheel across a sunset sky as one shape-shifting cloud, with waves rippling through it as it stretches, folds and tilts. Every so often the flock splits into separate clouds or merges back into one, with birds streaming between them. Now and then a hawk dives in and the flock bursts open around it. Tags: `nature`, `calm`, `particle`. Palette: `sunset`.

### Breakout

![breakout](docs/screenshots/breakout.png)

A brick breaker played by an autopilot. A wall of glossy bevelled bricks in one of several patterns (solid, diamonds, wave, chequers, arch) fills the top of the panel, with a sheen sweeping across it. The paddle reads where the ball will land and angles its returns at what's left of the wall. Steel bricks crack on the first hit and break on the second; bomb bricks blow up their neighbours, sometimes setting off a chain. Broken bricks shower shards and sometimes drop a capsule: a wider paddle, multiball, twin lasers or a slower ball. A cleared wall flashes and the next pattern shimmers in; losing the third life brings the wall crashing down before a new game. Tags: `game`, `retro`, `energetic`. Palette: `neon`.

### Bubbles

![bubbles](docs/screenshots/bubbles.png)

An aquarium with bubbles rising through shafts of light. Streams of shaded bubbles rise and wobble from vents in the sandy bed and from the sand itself, growing as they go and popping at a shimmering waterline, while light shafts sway down through the water and kelp sways over the rocks. Every so often a vent burps a big burst of bubbles, and now and then a little school of fish swims across. Tags: `particle`, `calm`, `nature`. Palette: `ocean`.

### Candles

![candles](docs/screenshots/candles.png)

A row of pillar candles and tall tapers on a glossy table among pine sprigs, holly and baubles. Each flame is an anti-aliased teardrop (blue base, white-yellow core, orange tip) that flickers and sways, and the flames light the wall, table and wax around them. Draughts run along the row bending each flame in turn, sometimes blowing one out in a curl of smoke until it relights. Tags: `festive`, `calm`. Palette: `sunset`.

### Cityscape

![cityscape](docs/screenshots/cityscape.png)

A city skyline at night, scrolling past in three layers of depth. Far towers fade into the haze under a moonlit, starry sky while nearer blocks with spires, crowns and masts pass in front. Windows switch on and off as people come and go, and the city slowly fills up and empties again. Neon signs glow on the nearer buildings, one flickering every so often. Rooftop warning lights blink, cars run along the street, a lit train crosses the viaduct now and then, and planes drift over with their strobes flashing. Tags: `nostalgic`, `energetic`, `dark`. Palette: `neon`.

### Contraption

![contraption](docs/screenshots/contraption.png)

An endless Rube Goldberg-style machine on a workshop bench. The camera pans along a chain of gizmos put together at random, each one passing a marble on to the next. A bucket elevator lifts it to rattle down zigzag ramps, a row of dominoes topples, a seesaw flings a marble into a funnel, and a sinking bucket hauls a gate open on a pulley. A Newton's cradle swings, a falling hammer rings a bell, a lever flicks a dart into a balloon that bursts in confetti, and a cannon fires the marble through a hoop. Spent gizmos stay in their end state on the left, ready ones wait on the right, and each has a status lamp that blinks while it fires. Big gears turn on the pegboard wall behind. Tags: `energetic`, `nostalgic`. Palette: `sunset`.

### Conveyor

![conveyor](docs/screenshots/conveyor.png)

A night shift on a little factory production line. The belt moves each part one station along, then pauses while every station works at once. A hopper drops a blank, and a press slams down and stamps it into a gear, a tin, a toy duck, a ball or a robot in a burst of sparks. A booth sprays it with paint, it glows under a drying lamp, and a laser scanner sweeps it while a stack light shows green or red. Rejects drop through a trapdoor into a bin under a spinning red beacon. An overhead gantry picks the good parts off the end and packs them into a crate, and a full crate is lidded and slides away for an empty one. Tags: `linear`, `retro`. Palette: `neon`.

### Countdown

![countdown](docs/screenshots/countdown.png)

A live countdown to midnight on New Year's Eve, read from the Pi's local clock: a glowing `N DAYS HH:MM:SS` until the new year, a pulsing seconds count through the last minute, and a huge digit that pops with every tick of the final ten seconds while fireworks build in the background. At midnight a volley of fireworks and confetti brings up a colour-cycling, bouncing "HAPPY NEW YEAR" for the first hour of 1 January, then it starts counting to the next year. Tags: `newyear`, `calm`. Palette: `neon`.

### Crackers

![crackers](docs/screenshots/crackers.png)

Christmas crackers in shiny patterned foil are tugged in jerks until they snap, with a flash, sparks and confetti. The torn halves spin away and a little toy or gift pops out and tumbles off the screen. Two or three are on screen at once. Tags: `festive`, `energetic`. Palette: `sunset`.

### Encounters

![encounters](docs/screenshots/encounters.png)

A vast mothership hovers over a landing site and trades a five-note tune with the light boards on the ground. The ship echoes each phrase in colour across the light pods on its rim, then speeds up into a jam of colour chasing around the rim that ends in a blinding flare. Tags: `calm`, `nostalgic`, `retro`. Palette: `neon`.

### Equalizer

![equalizer](docs/screenshots/equalizer.png)

A hi-fi spectrum analyser dancing to a song it makes up. Segmented LED bars coloured by height, with peak-hold caps, faint unlit LEDs that pulse with the kick, and a reflection in the floor. A synthesised track drives them: kick, snare, hats, a bass line and a lead melody, moving through intro, verse, chorus and breakdown every eight bars with a crash at each change. Tags: `retro`, `energetic`. Palette: `neon`.

### Fairy Lights

![fairylights](docs/screenshots/fairylights.png)

Strings of Christmas bulbs and warm LED wire draped in swaying catenaries over soft bokeh, each running its own chase, wave, twinkle and breathe programme. Surges race along the front string shedding glitter, and one bulb is faulty. Tags: `festive`, `calm`. Palette: `neon`.

### Fireplace

![fireplace](docs/screenshots/fireplace.png)

A cosy living room panorama: a snowy window between curtains, an armchair, a brick hearth with wreath, candles and swaying stockings over a crackling cellular fire, and a twinkling Christmas tree, all lit by flickering firelight. Logs crackle every few seconds, flaring the fire and popping embers onto the hearth, and a black cat sometimes wanders in to sit by the fire. Tags: `festive`, `calm`, `nostalgic`. Palette: `sunset`.

### Fireworks

![fireworks](docs/screenshots/fireworks.png)

New Year fireworks over a night-time city skyline, reflected in a river. Rockets climb on sparking trails and burst as peonies (some two-colour), chrysanthemums, drooping gold willows, tilted rings, palms and strobing crackle shells, with matched pairs either side of the panel. The bursts leave drifting smoke and light up the rooftops beneath them, and every 45 seconds a finale fills the sky with a rapid volley of shells. Tags: `newyear`, `energetic`. Palette: `neon`.

### Flappy

![flappy](docs/screenshots/flappy.png)

A little bird with a lantern flapping through a crystal cave. An autopilot steers it between jagged stalactites and stalagmites while crystals glow in the palette colours and glow-worm threads hang from the ceiling. It scores a point for every gap and keeps a best score, but now and then it clips the rock: a burst of feathers, a jolt, a tumble and a fade back to the start. Bats flutter past in the background from time to time. Tags: `game`, `retro`. Palette: `neon`.

### Gradient

![gradient](docs/screenshots/gradient.png)

Slow flowing silk of palette colour. A diagonal colour loop drifts across the panel, bent by two interfering warps so the bands meander and pinch, with soft fold shading like light on draped fabric. Every few seconds a bright sheen sweeps across with a scatter of glints. Tags: `abstract`, `calm`. Palette: `ocean`.

### Lava Lamp

![lavalamp](docs/screenshots/lavalamp.png)

Wax blobs rising and sinking in a wide lava lamp. A dozen metaballs heat up in the molten pool along the bottom, rise and stretch as they go, then cool at the top and sink back. Where they meet they merge into one glowing body with a bright waxy rim, and pinch apart again as they drift. Every so often the pool surges and a fresh blob bulges up out of it, while a cold blob resting at the bottom melts back in. Tags: `abstract`, `calm`, `liquid`. Palette: `sunset`.

### Life

![life](docs/screenshots/life.png)

Four rival colonies living by the rules of Conway's Game of Life, under glass. Cells glow as soft round dots that fade in as they're born and leave embers as they die. A newborn cell takes the colour of most of its three parents, so colonies grow, clash and take ground from each other. Every so often a spore splashes a fresh patch of life into a quiet stretch with a ripple of light, and now and then a glider gun is planted at one end and fires gliders down the panel. When the dish settles, a bright plough line sweeps across and sows it afresh. Tags: `abstract`, `calm`, `geometric`, `retro`. Palette: `neon`.

### Lightning

![lightning](docs/screenshots/lightning.png)

A thunderstorm rolling over dark hills. Two layers of cloud drift overhead while rain slants down. Every few seconds lightning strikes: a jagged, branching bolt flickers through its return strokes, glowing and lighting up the clouds and hills around it, then fades through an afterglow. Sheet lightning flashes inside the clouds in between, and the odd bolt arcs from cloud to cloud. Tags: `energetic`, `dark`, `nature`. Palette: `neon`.

### Mandelbrot

![mandelbrot](docs/screenshots/mandelbrot.png)

A slow tour of the Mandelbrot set's deep valleys. The view dives into one famous region after another (seahorse valley, elephant valley, spirals, a mini-brot), turning slowly as it zooms through eleven doublings, with smooth escape-time colouring cycling through the palette and a glow along the set's filaments. Each dive fades out to the next stop. Tags: `abstract`, `geometric`. Palette: `sunset`.

### Matrix Rain

![matrix](docs/screenshots/matrix.png)

Digital rain of glowing glyphs in two depths. Columns of angular, procedurally generated glyphs fall in cell steps, each led by a white-hot head and trailing off into the palette colour, with glyphs flickering and changing as they fall. A dimmer layer of smaller glyphs falls behind, and lit glyphs bloom. Every so often a cascade sweeps across the panel, launching a bright new drop in each column it passes. Tags: `retro`, `dark`. Palette: `forest`.

### Outrun

![outrun](docs/screenshots/outrun.png)

A night drive down a synthwave highway. A generic sports car seen from behind races towards a banded sunset sun under a starry sky, past neon-rimmed mountains, palm silhouettes and lamp posts, over a glowing grid. The road swings left and right; the car turns into each bend, showing its flank, with its brake lights flaring as it slows for the corner. Every so often it shifts gear with a pop of exhaust flame. Tags: `game`, `retro`, `energetic`, `nostalgic`. Palette: `sunset`.

### Plasma

![plasma](docs/screenshots/plasma.png)

Demoscene plasma: two warped sine sheets and rings from two hotspots wandering on Lissajous paths, run through a cycling palette with thin bright contour filaments. Every few seconds a hotspot pulses, its rings surging outwards while the palette races. Tags: `abstract`, `calm`. Palette: `neon`.

### Polyhedrons

![polyhedrons](docs/screenshots/polyhedrons.png)

Glowing 3D wireframe solids (tetrahedron, stella octangula, cube, octahedron, icosahedron, dodecahedron, prisms) spread across the panel, each drawing itself in, spinning with depth-shaded edges and vertex glints, then spinning up and shattering into sparks with a shockwave ring. Tags: `geometric`, `particle`, `dark`. Palette: `neon`.

### Presents

![presents](docs/screenshots/presents.png)

Wrapped Christmas presents, rendered as shaded 3D boxes with patterned paper, ribbons and bows, tumble down beneath swags of twinkling fairy lights. They bounce and squash on landing with a puff of snow, then stack into a pile along the floor. Older presents pop away in a burst of sparkles so the pile keeps changing. Tags: `festive`, `calm`. Palette: `ocean`.

### Primes

![primes](docs/screenshots/primes.png)

A machine counting up through the primes. Every whole number scrolls past on a tape, six to a column, so the primes (after 2 and 3) can only land on two rows and the multiples of 2 and 3 fall into stripes. Each composite lights up in the colour of its smallest prime factor as the sieve strikes it, then dims; each prime flares and keeps a glow, and twin primes are linked. A strip under the tape plots the gap since the previous prime, and a small histogram at the bottom centre keeps a running count of gap sizes, lighting the latest. A new record gap flashes the histogram and is bracketed on the tape. Tags: `geometric`, `dark`, `calm`. Palette: `neon`.

### Reaction Diffusion

![reaction](docs/screenshots/reaction.png)

Gray-Scott reaction-diffusion growing coral, spots and worms. Two simulated chemicals feed and consume each other, growing organic patterns that split, branch and creep. The feed and kill rates vary along the panel and drift slowly, so one stretch breeds dividing spots while another grows coral or a labyrinth, each zone in its own shade, and the borders between them shift. Every so often fresh drops are seeded into the quietest stretch, and a dish that dies out or saturates is reseeded. A soft emboss makes the patterns read as raised wax. Tags: `abstract`, `calm`, `nature`. Palette: `ocean`.

### Reel-to-Reel

![reeltoreel](docs/screenshots/reeltoreel.png)

A close-up of a sci-fi mainframe tape drive. Two metal reels fill the panel, cut off top and bottom, so the hubs almost reach full height. The brown tape pack shows through the flange windows. The drive plays, stops, rewinds and fast-forwards at random. One pack grows as the other empties, and the near-empty reel spins fastest. The tape runs down round guide rollers and across the head block. It brakes hard after a fast wind. Between the reels, a panel of indicator lamps blinks faster the harder the drive works, and lit mode lamps show the transport state. Tags: `calm`, `nostalgic`, `retro`. Palette: `sunset`.

### Rings

![rings](docs/screenshots/rings.png)

Rain on a lantern-lit pond at night. Raindrops land on the water and their rings spread, cross and bounce off the banks (a real wave simulation). The ripples bend the reflected sky and break the lantern and moon reflections into wavering streaks while lily pads bob on the surface. Every so often a fish rises with a big splash and a burst of droplets. Tags: `liquid`, `calm`, `nature`. Palette: `sunset`.

### Santa

![santa](docs/screenshots/santa.png)

Santa's sleigh and reindeer (Rudolph's nose glowing) fly over a snowy village at night under a moon and aurora, dropping gifts down chimneys so the houses light up. Tags: `festive`, `calm`, `nostalgic`. Palette: `ocean`.

### Scanlines

![scanlines](docs/screenshots/scanlines.png)

An old phosphor oscilloscope seen through a CRT. A slow sweeping beam draws a drifting sine, a heartbeat and a sample-and-hold digital line that linger with phosphor persistence and a soft bloom, under scanlines, a faint slowly rolling hum bar, drifting grain and a vignette. Tags: `retro`, `dark`. Palette: `neon`.

### Slosh

![slosh](docs/screenshots/slosh.png)

Water sloshing in a rocking tank, with a rubber duck along for the ride. The tank rocks near one of its natural sloshing frequencies, so a rolling standing wave builds and fades, simulated as shallow water with reflections off the walls. Every so often the tank is knocked: a hump of water heaves up at one wall and runs across, and water racing up a wall throws spray that rains back down. Wind chop ruffles the surface, foam rides the fast water and caustics shimmer below. Tags: `liquid`, `calm`. Palette: `ocean`.

### Snow

![snow](docs/screenshots/snow.png)

Snow falling on a quiet winter night at the edge of a wood. Flakes drift down at three depths past snow-capped pines and a fence, glittering as they cross the cone of a street lamp. The wind comes and goes in gusts that sweep the snow sideways and whip spindrift off the ground. Snow settles where it lands, so drifts build up in the lee of the fence posts, and the snowfall rises and fades between flurries and heavy snow. Now and then a fox trots across, leaving pawprints that slowly fill back in. Tags: `particle`, `calm`, `nature`. Palette: `mono`.

### Snowball Fight

![snowballs](docs/screenshots/snowballs.png)

Two teams of kids battle across a snowy park at night, lobbing snowballs on high arcs between crenellated snow forts. Hits chip the walls (which the kids patch up), knock kids flat in a puff of snow, or send the snowman's hat flying; every so often a whole team pops up for a volley. Tags: `festive`, `energetic`. Palette: `ocean`.

### Snowflakes

![snowflakes](docs/screenshots/snowflakes.png)

Large, randomly generated six-fold snowflakes (branches, plates, rings and tip ornaments) drift, spin and tumble down at three depths with an icy glow and glinting tips. Tags: `festive`, `calm`, `nature`. Palette: `ocean`.

### Solar System

![solar](docs/screenshots/solar.png)

An orrery of the Sun and its eight planets in perspective, with periods compressed so even Neptune visibly moves. Each planet is a shaded sphere lit from the Sun's side, so planets wax and wane as they swing round, and one passing in front of the Sun crosses it as a dark disc. Jupiter's bands and red spot turn, Saturn wears its rings, Earth shows continents, ice caps and drifting cloud, and moons circle Earth and Jupiter. The Sun's surface boils under a slowly turning corona and flares now and then. An asteroid belt drifts between Mars and Jupiter, and every so often a comet swings round the Sun with its tail streaming away from it. Tags: `nature`, `calm`, `dark`. Palette: `mono`.

### Starfield

![starfield](docs/screenshots/starfield.png)

Cruising through deep, dark space. Stars stream out from a slowly drifting vanishing point, brightening and leaving motion streaks as they pass. Every 18-30 s the ship jumps to hyperspace: the stars stretch into long lines, the view flashes and it drops back to cruise. Now and then a comet sails across with a glowing tail. Tags: `particle`, `calm`, `dark`. Palette: `mono`.

### Strobe

![strobe](docs/screenshots/strobe.png)

The strobe dots on a turntable platter's edge, lit by its orange pitch lamp. Four rows of domed dots ring a platter seen side-on against the dark, bunching up and narrowing towards the ends as the cylinder turns away. One row locks still while the others creep forwards or back, and every so often the pitch glides smoothly to a new setting so a different row settles or the creep changes pace. Tags: `retro`, `geometric`, `linear`. Palette: `mono`.

### Tetris

![tetris](docs/screenshots/tetris.png)

A falling-block puzzle played in four wide wells side by side, each by an autopilot with its own personality: some tidy and patient, some greedy and careless. Bevelled glass blocks slide and turn into place as they fall, with a faint ghost showing where they'll land, and some get slammed down. Completed rows flash and burst into sparks, lighting up the wall behind the well. Clearing two or more rows at once fires a bolt to a neighbouring well, pushing rows of garbage up from below. Each well speeds up as it levels up, shown on a meter beside its next-piece preview. When a well tops out its blocks grey over and crumble away, and it starts again. Tags: `game`, `retro`. Palette: `neon`.

### Traffic

![traffic](docs/screenshots/traffic.png)

A motorway at night seen from above. Two lanes each way flow past a central reservation lined with streetlights, with cars and trucks following each other so traffic bunches and stretches as the density rises and falls. Faster cars indicate, pull out to overtake and pull back in; headlights throw beams up the road and taillights flare under braking. Every so often someone brakes hard and a wave of brake lights runs back up the lane, and now and then a police car tears through with its blues flashing as traffic moves over. Tags: `linear`, `energetic`, `dark`. Palette: `neon`.

### Trench Run

![trench](docs/screenshots/trench.png)

Death Star trench assault -- a chase-cam run through a zooming trench, weaving between full-height wall buttresses and gun turrets that protrude from the sides. Tags: `game`, `retro`, `nostalgic`, `energetic`. Palette: `mono`.

### Tunnel

![tunnel](docs/screenshots/tunnel.png)

Demoscene tunnel: flying down a panelled tube of light. The classic lookup-table tunnel, squashed into an ellipse so its walls fill the wide panel. Glowing seams and lit panels rush past, the tube slowly twists and the vanishing point wanders as if the tunnel bends. Bright light rings appear out of the fog and sweep past the camera. Every so often the ship surges: the walls blur by at several times the speed, the twist reverses and (with flashes on) the fog lights up. Tags: `abstract`, `energetic`, `retro`. Palette: `neon`.

### Waves

![waves](docs/screenshots/waves.png)

Night swell rolling in from the horizon under a low moon. Swells grow as they near the shore, peel into white water from their highest point and throw spray, foam lingers in the shallows and the moon lays a glittering path across the water. Tags: `nature`, `calm`. Palette: `ocean`.

## Features

- **46 procedural effects** with tag-based selection and auto-rotation
- **Custom tags** assignable to any effect via settings YAML for personalised groupings
- **Occasion switches**: festive, New Year (or any seasonal) effects only rotate while their HA switch is on
- **Home Assistant integration** via WebSocket (entity state) and MQTT (control)
- **Live control** from HA: on/off, brightness, effect, palette, tag filter, speed, scene
- **State survives restarts**: HA's last selections are restored from retained MQTT state
- **Scene-based config** in validated YAML with layered settings and env var overrides
- **Emulator mode** for local development (no Pi required)
- **Smooth transitions** between effects (1-second crossfade, every minute by default; the interval is adjustable from Home Assistant)

## Quick start

```bash
uv venv && uv pip install -e ".[dev]"
python -m wideboy                            # emulator at http://localhost:8888
python -m wideboy --test-pattern             # test pattern (verify panel wiring)
```

Requires Python 3.11+. The emulator uses [RGBMatrixEmulator](https://github.com/dfirestone/RGBMatrixEmulator).

## Project layout

```
wideboy/
├── settings.yml              # default config
├── settings.local.yml.example # template for local overrides
├── secrets.yml.example       # template for HA/MQTT credentials
├── scenes/                   # scene files (defaults.scene picks one)
├── palettes.yml              # colour palettes
├── fonts/                    # bebas-neue, montserrat-extrabold (OFL), white-rabbit, bitstream-vera, fontawesome-solid
├── assets/backgrounds/       # user-provided slideshow images
├── systemd/                  # systemd service unit
├── scripts/                  # utility scripts (screenshot capture)
└── src/wideboy/
    ├── __main__.py           # entrypoint + main loop
    ├── config.py             # pydantic-settings models
    ├── display/              # emulator + hardware backends + remap
    ├── core/                 # controller, scene loader, factory, layer base, anchoring
    ├── backgrounds/          # image, slideshow, gif, procedural (46 effects)
    ├── widgets/              # clock, tile_grid
    ├── services/             # HA WebSocket + MQTT/HASS
    └── render/               # text, icons, palette, brightness, anim
```
