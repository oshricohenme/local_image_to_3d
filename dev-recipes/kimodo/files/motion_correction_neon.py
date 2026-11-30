"""Makes Kimodo's MotionCorrection (C++, written for x86 SSE/AVX) build on Apple Silicon. argv: the MotionCorrection folder.

- SSE intrinsics come from sse2neon (NEON translations) instead of <immintrin.h>; -msse4.1 -mavx are dropped.
- Compiler.h defines FORCE_INLINE for GCC and MSVC only; clang gets GCC's definition.
- Scalar.h uses labs/llabs without <stdlib.h>, which glibc's math.h pulls in and Apple's doesn't.
- Vector::Swizzle(x, y, z, w) uses AVX's _mm_permutevar_ps, which sse2neon lacks: done per element instead.
Each edit must apply exactly once, so a moved upstream pin fails here instead of building something different.
"""
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
EDITS = [
    ("CMakeLists.txt", "-Wall -Wextra -msse4.1 -mavx", "-Wall -Wextra"),
    ("src/cpp/Math/SIMD.h", "#include <immintrin.h>", '#include "sse2neon.h"'),
    ("src/cpp/Compiler.h", "#elif defined(COMPILER_GNUC)\n", "#elif defined(COMPILER_GNUC) || defined(COMPILER_CLANG)\n"),
    ("src/cpp/Math/Scalar.h", "#include <math.h>\n", "#include <math.h>\n#include <stdlib.h>\n"),
    ("src/cpp/Math/Vector.inl",
     "        uint32_t const elem[4] = { xIdx, yIdx, zIdx, wIdx };\n"
     "        __m128i vControl = _mm_loadu_si128(reinterpret_cast<const __m128i*>(&elem[0]));\n"
     "        return _mm_permutevar_ps(m_data, vControl);\n",
     "        alignas(16) float v[4];\n"
     "        _mm_store_ps(v, m_data);\n"
     "        return _mm_setr_ps(v[xIdx], v[yIdx], v[zIdx], v[wIdx]);\n"),
]
for name, old, new in EDITS:
    path = root / name
    text = path.read_text()
    if text.count(old) != 1:
        sys.exit(f"{name}: expected one {old.strip()!r}, found {text.count(old)}; Kimodo's MotionCorrection changed")
    path.write_text(text.replace(old, new))
print("MotionCorrection patched for Apple Silicon")
