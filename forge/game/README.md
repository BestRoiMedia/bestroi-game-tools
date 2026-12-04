# Forge game language v1

A `.forge` file whose root is `game` describes a scene, an actor and a state machine. Compile it with the native Forge CLI from the Forge root.

```sh
build/forge game build training.forge --out package/training.json
```

The standalone compiler accepts `forge_gamec training.forge --out package/training.json`. Both write a deterministic `forge.game/1` JSON package. Load the package through the C++ `forge::game::loadProgram` API. Scene and actor resources are packaged separately, under paths relative to the compiled JSON. The host understands the corresponding resource formats.

`forge game build` and the `game_build` agent command report one-based `line` and
`column` fields for source errors. For example, when both contacts on a held prop
name the same hand, the diagnostic points to the socket in the `support` declaration.
The package destination must be separate from the source recipe and from the scene,
actor and prop resources that the finished game will load.

```text
game training {
    scene hall "room/dojo.scene"
    actor kenshi "actors/samurai.bin" at [-50cm, 0m, 1.2m]
    zone mat at [0m, 0m, 0m] radius 75cm
    bind acknowledge "g"
    event bell
    counter points 0
    initial approach

    state approach {
        status "Walk to the mat."
        on mat -> ready
    }
    state ready {
        status "Press G when ready."
        on acknowledge -> complete add points 1
        on bell -> approach
    }
    state complete { status "Practice complete." }
}
```

## Grammar

```ebnf
game        = "game" name "{" { declaration } "}" ;
declaration = "scene" name string
            | "actor" name string "at" position
            | "attachment" name "on" socket "{" { mount_field } "}"
            | "zone" name "at" position "radius" length
            | "bind" name string
            | "event" name
            | "counter" name integer
            | "initial" name
            | "state" name "{" { statement } "}" ;
statement   = "status" string
            | "on" name "->" name [ "add" name integer ] ;
position    = "[" length "," length "," length "]" ;
angles      = "[" angle "," angle "," angle "]" ;
mount_field = "mesh" string | "offset" position | "rotate" angles
            | "pivot" position | "curl" finger scalar
            | "holdAt" position | "holdRotate" angles | "holdBase" name
            | "holdSettle" length | "holdPose" name "at" position "rotate" angles [ "settle" length ]
            | "support" socket "at" position "during" "[" name { "," name } "]" ;
```

- An identifier begins with an ASCII letter or underscore. It can then include digits. Strings use double quotes and JSON escapes. Spaces and newlines separate tokens. Semicolons can separate declarations or state statements. Line comments start with `#` or `//`.
- Positions and radii use `m`, `cm`, or `mm` attached to the numeric value. The compiler converts them to metres. A zone uses a sphere with a positive radius. Hosts dispatch its name when the actor's position enters the sphere. Independent zones follow declaration order when entered together.
- Each game declares one scene, one actor, and one initial state. Resource paths use forward slashes and can contain subdirectories. Absolute paths and parent-directory segments are invalid.
- `event` declares a host event. `bind` and `zone` each declare their own event in that same namespace. The host translates a key press to the event specified by its binding. Key strings use lowercase ASCII, digits and underscores. A host documents the keys and native events it delivers.
- `on` consumes an event in the enclosing state, optionally adds a signed integer to a declared counter, and enters the target state. A state accepts at most one rule per event. On an ignored event the session keeps its state and counters. A state with no rules stays active until reset.
- `status` supplies the current state's optional player-facing text. `Session::reset` restores the initial state and all counter defaults. Overflow rejects a transition. Declarations and transitions can reference names defined later in the same source.

## Authoring a held prop

An attachment names a visual supplied by the host and the actor socket that carries it. This example positions a lantern handle in the hand.

```text
attachment lantern on RightHand {
    mesh "props/lantern.scene"
    offset [3mm, 0mm, 0mm]
    rotate [0deg, 10deg, 5deg]
    pivot [0mm, 0mm, 25mm]
    curl thumb 0.65
    curl index 0.8
    support LeftHand at [0mm, -65mm, 0mm] during [carry, examine]
    holdAt [0mm, 1100mm, -300mm]
    holdRotate [0deg, 15deg, 0deg]
    holdBase idle
    holdPose examine at [0mm, 1350mm, -25cm] rotate [0deg, 25deg, 0deg]
}
```

`offset` locates the contact point in the socket's frame. `pivot` identifies the point on the prop that meets it. The host subtracts the pivot, rolls about prop-local Z, applies X pitch and Y yaw, then adds the offset. The three values are written in X, Y, Z order as `[pitch, yaw, roll]`. The rotation matrix is `Ry(yaw) * Rx(pitch) * Rz(roll)`, so adjusting roll leaves the direction of the prop’s long Z axis fixed. Translation and rotation default to zero. Angles accept `deg` or `rad`. A host with articulated hands can apply independent `thumb`, `index`, `middle`, `ring` and `little` curl values from 0 to 1. Omitted curls leave that finger's clip pose to the host. Socket names, supported props and their local axes belong to the host's art assets.

`support` places a second contact point in prop space for selected clips. A host can reach that point with the named limb, subject to the rig’s range of motion, and fade the contact through transitions.

For the clips listed under `support ... during`, `holdAt` places the prop origin in actor space and `holdRotate` sets its actor-space orientation. Supply both fields together. Actor +Y is up and −Z is forward. The angles use the same [pitch, yaw, roll] convention as `rotate`. The actor’s world translation and facing carry the entire hold pose. An optional `holdBase` names a body clip for the host to sample when realizing that pose. Other clips continue to use the socket-relative mount.

Use `holdPose` to give an individual support clip its own position and orientation. In the example, carrying the lantern uses the default hold and examining it raises the lantern. For a standing character, `holdSettle` lowers the pelvis with feet planted. A variant can override that distance with `settle`.

## Build the game module alone

```sh
cmake -S game -B build-game
cmake --build build-game
ctest --test-dir build-game --output-on-failure
```

The C++20 target `forge_game_runtime` includes the compiler, package reader and event evaluator. It uses Forge's pinned JSON dependency and can be embedded independently of the geometry and Metal targets. The contract test exercises a spatial training sequence and a turn-based crate puzzle through the same session API.
