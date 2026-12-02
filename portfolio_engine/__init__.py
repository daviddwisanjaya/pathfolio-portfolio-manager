"""Personal portfolio recommendation engine (US markets)."""
import os as _os

# Cap math-library threads before numpy loads: unlimited OpenBLAS threads reserve a lot of memory
# per process (and crashed parallel runs on an 8 GB machine). Override by setting the variables.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_v, "4")
