# One character under several script names

## How it works now

The server supplies current backgrounds for a stock Gothic II import. An existing installation picks up profile changes without rebuilding or editing the sealed import. Mods can override them in `ai/characters.json` or `ai/prompts.json`. Standalone games keep their own profiles.

The game often gives one character a separate script name in every world, and memory is stored by script name. The server joins these names, so a character met in one region continues the acquaintance in another.

The [backgrounds](../server/src/gothic_ai/gamedata/prompts.json) describe a character's role at a particular stage of the story. [PersonaProvider](../server/src/gothic_ai/persona.py) selects one biography by script name and includes the personality card and available speech examples. A novice on gate duty can have a different background later at sea. Neither profile belongs to everyone with the same display name.

Keep quest results, promises and encounters in the current save. For unnamed residents, describe the job and routine the game gives them. When adding a character, put the short background in `biographies` and check both the NPC's own reply and the brief seen by other speakers. A replacement card clears the previous background. To keep it, use `"_op": "merge"` on the card. An empty `biography` clears it even on a merge. Without a card or biography, the server falls back to the resident's name and setting.

- **Who is one person.** [people.json](../server/src/gothic_ai/gamedata/people.json) lists the names of each character. A mod adds, replaces or removes entries with its own `ai/people.json`. [identity.py](../server/src/gothic_ai/identity.py) answers which names belong together. A name listed for two people is used for neither, with a warning in the log. A display name or a persona never joins characters.
- **What is shared.** Messages, summaries and `recall` in [memory.py](../server/src/gothic_ai/memory.py), sightings in [sightings.py](../server/src/gothic_ai/sightings.py), and knowledge about people and the hero's fame in [people_knowledge.py](../server/src/gothic_ai/people_knowledge.py). An event keeps the name it happened under and is read under all names of the person. Nothing is copied, so a load rolls everything back as before.
- **What stays with the name.** The current intent and the known chests: they belong to the world the character stands in.
- **Old saves.** Conversations already stored under the names of one person are read together. Summaries written separately stand side by side until the next summary covers them all.
- **Residents of one persona.** Archetypes of a mod with the same `ai_persona` used to share one key and therefore one memory. The engine now names each by its archetype id (`ContentRegistry::npcAiKey`), and the server gives them the card, voice, habits and community of the persona after all mods are applied. It finds them in the data files that `mod.json` lists. A persona used by one archetype keeps its name. Memory written earlier under a shared persona is not assigned to anyone, because its owner is unknown.

**Switch:** `serve --no-identity` keeps a memory per script name.

**Checks:** `server/tests/test_identity.py` covers a talk in another region, a reconnect, a load before the acquaintance, summaries, `recall`, sightings, rumours between two guards of one name and the choice of the addressee. `gothic-ai-bridge-contract` and `gothic-modkit-v2-contract` cover the key of the engine.

**Limitations.**

- Backgrounds are static. A character can still invent details or contradict an earlier conversation. The server only loads the selected profile during play and makes no wiki requests.

- Trust, deals, promises and the hero's crimes are still kept per script name.
- Two placements of the same archetype have one key and one memory. In the original game this concerns four groups of ordinary bandits. Telling them apart needs a placement id in the protocol.
- In `lore.json`, `story.json` and dialogs, address residents of a shared persona by archetype id. A command addressed to the persona reaches the first of them.
- A persona set by a patch (`patches/*.json`), or in a mod without an `ai/` folder, is not seen by the server: such residents of a shared persona need cards under their own ids.
- Characters whose identity the game leaves unclear are not joined.

## Plan and log

2026-12-27. Added English backgrounds for the original speaking roles and routine descriptions for unnamed residents. Check the stage-specific prompts and card fallback with `server/tests/test_persona.py`.

2026-12-26 — [#2418](https://github.com/kaifaty/GothicAI/issues/2418). Joined names, the engine key for shared personas and the first list of people. It was checked with server tests and engine contracts, not in the game: no test machine had a base in the current format. The first game check should be a talk with one character in two worlds.
