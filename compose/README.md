# Exact affine composition

[chain](src/lib.rt) multiplies the three rows of a parent frame A by the
homogeneous matrix of a child B. A holds twelve signed 32-bit entries.
The child's first three rows and its scale w hold signed 64-bit entries.
Its fourth row is (0, 0, 0, w). The twelve output entries fit signed 128
bits because each term has magnitude at most 2⁹⁴ and there are four terms
in a dot product.

The [entrywise specification](specs/Lib.antt) fixes every coefficient.
The [action proof](proofs/Lib.antt) also establishes that for **every**
homogeneous integer point p, the three coordinates of (A B) p agree with
A (B p). Its linearity and scaling arguments use the signed integer ring.
With w = 1 the composition transforms a point by the child first. The
parent's translation contributes only to the last column. A zero w lets a
caller process higher precision blocks without adding that translation
more than once.

Build `//composecli`. Send one request per LF-terminated line containing
25 signed decimal integers separated by single spaces. Send A and B's
three rows each in row-major order followed by w. Each output line holds
twelve row-major entries. A malformed request rejects the entire batch
with status 1 and no output. The command-line adapter and any rational
decomposition or reconstruction are outside the integer proof.

```sh
printf '0 -1 0 10 1 0 0 20 0 0 1 30 1 0 0 2 0 1 0 3 0 0 1 4 1\n' | bazel-bin/composecli/composecli
python3 tests/compose.py bazel-bin/composecli/composecli
```

The example rotates the child's translation (2, 3, 4) through a quarter
turn around Z and adds (10, 20, 30), giving (7, 22, 34).

## Whole placement chains

A request starting with `C ` supplies zero or more frames in child-first
order. Each frame has twelve signed 32-bit decimal entries, each followed
by one space. LF terminates the request. For example, `printf 'C \n'`
requests the identity. All but the final product must fit signed 64-bit
entries. The final product uses signed 128-bit entries. Any bad request
refuses the batch without output.

[The chain proof](../chain/specs/Lib.antt) relates the entire product to
successive transformations on a homogeneous point. The [placement tool](../tools/compose_frames.py)
also runs this mode for integral rotation bases. It clears translation
denominators, splits large integer translations into signed base-billion
digits and checks the product for every digit position. The ordered frames,
rational decomposition and recombination still come from Python.
