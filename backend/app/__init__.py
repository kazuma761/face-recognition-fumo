import os as _os

# numpy's OpenBLAS reserves a buffer per core at import (about 350 MB of commit on a 16-thread
# Windows laptop, per process). Matrix work here is small, so one BLAS thread is enough; ONNX
# Runtime and OpenCV use their own thread pools. Must run before numpy is imported.
for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_k, "1")
