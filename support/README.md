# Files that these programs don't support

[support::supported](src/lib.rt) searches the bytes of an IFC file for four patterns. Every program that reads an IFC file
calls it before it answers. If a pattern occurs, the program writes the line `NOT SUPPORTED`, nothing else, and ends with
exit code 65. That says nothing about the quality of the file.

| Pattern | With other bytes in between |
| --- | --- |
| `\S\'` | yes, also without |
| `*` and `/` | only with |
| `/*/` | no |
| a zero byte | |

"Other bytes" are all bytes outside 0x20 to 0x7E, such as a line break. The search covers all bytes of the file, also inside
texts and comments, so it refuses some files that are fine, such as one with a web address that contains `/*/`.

[specs.Refused](specs/Lib.antt) defines the four patterns. `supported` is proved to answer `false` exactly if one of them occurs.
That each program calls it, the line and the exit code are outside the proof. A test covers them.

What stands before the IFC file on standard input, such as a first line, a schema or a profile, is split off first. If that
fails, the program ends with its own exit code as before. With code 65, the schema or the rules may not have been checked yet.
