# Native sparse material contact

The numerical matrix is the same finite-strain implicit material metric
used by the portable contact implementation. The Mac worker uses Apple's
official Accelerate sparse Cholesky; exact unchanged matrix sparsity
reuses the factor allocation via SparseRefactor. A different active
pattern automatically receives a new factor. An indefinite matrix
returns its genuine numerical status, not a silently changed model.

Only the local authorized resident renderer and a short-lived authorized
studio replay can request the exact numeric solve. The binary payload is
canonical lower-triangle matrix entries plus a right-side vector; no
pose, image, model, command, or filename leaves the local process.
Worker startup is lazy, source-content-addressed, and shutdown closes
the specific process. Other platforms retain the portable numerical
solver. No consumer or wardrobe solver selection is changed by adding
this transport.

Measured isolated actual enrolled Short material matrix (4,179 DOFs,
64,077 lower nonzeros): one-shot Accelerate Cholesky factor 6.83 ms,
solve 0.38 ms, relative residual 1.09e-14. Persistent process verified
five symbolic refactors 0.73–1.07 ms, solve 0.23–0.61 ms,
validation plus IPC 13.02–16.42 ms, relative residual
3.17e-15–7.87e-15. First cold compile/start 1.707 s.

The native linear solve is not evidence that the nonlinear garment
contact is qualified. The separate actual full fitted garment
experiment still leaves unresolved physical contact and strain; no
production paired garment solver selection is authorized or implied
by this transport.
