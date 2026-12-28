# Assets for close-range shots

Inspect what will fill the frame. Budget detail by projected size. Start with an original authored mesh or an asset with verified reuse rights. Keep the author, title, source, license, changes, units and file identity. Never place source credits over a requested clean film. Put them in delivery notes. If redistribution is not allowed, keep the asset out of the source package and explain the dependency.

For glTF inspect required extensions before import. Decode supported compression where necessary. Inspect scale, handedness, missing textures, separate wheel pivots, normals, UV seams, glazing thickness, material assignments and wheel radius. Check a neutral render before placing it under environment light. Use the silhouette and highlight flow to decide if bevels or extra geometry are warranted. A large triangle count alone proves little.

For a hero car preserve separate lamp lenses, LED emitters, tires, rims, glass and body panels. Recompute wheel spin from travelled distance. Move the entire assembly with one transform. Pitch the sprung mass separately. Check tread contact and brake response even when render sampling spans the shutter. Keep distant assets lighter where their silhouette still holds.

Run `node scripts/asset-audit.mjs manifest.json` on a local manifest whose assets contain file, author, license, source and changes. Relative paths are resolved within the manifest directory. The report verifies file identity and reads GLB metadata. Independently inspect rights and appearance.
