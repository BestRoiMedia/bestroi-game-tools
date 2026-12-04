# ios: Xcode helpers

`../_tools/ios/xcb.sh xcodebuild ...` serialises xcodebuild/simulator/device work across parallel agents with one
machine-wide lock (`/tmp/games_xcb.lock`, `XCB_LOCK` to override; stale locks cleared). From Go Commando's
`tools/ios/xcb.sh`, whose lock name only covered Go Commando agents.
