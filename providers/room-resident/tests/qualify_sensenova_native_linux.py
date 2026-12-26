"""Free, CPU-only Linux regression for the real upstream GGUF/OpenMP link contract.

Run in a Linux development container, with the official release checkout:
python3 tests/qualify_sensenova_native_linux.py /path/to/SenseNova-Decision
No CUDA, rental, model weights or credentials are needed.
"""
import argparse
import os
from pathlib import Path
import platform
import subprocess as sp
import sys
import tempfile

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent),str(HERE)]
from test_sensenova_gguf_pack import Packing,gp
from sensenova_stage import REV

def main(src):
    if platform.system()!="Linux":raise ValueError("This qualification specifically tests Linux/GNU OpenMP")
    rev=sp.check_output(["git","-C",str(src),"rev-parse","HEAD"],text=True).strip()
    if rev!=REV:raise ValueError("Use the pinned model-runtime release checkout: "+REV)
    # Check tracked source without editing it. On bind mounts some Git versions
    # need a stat refresh: git diff HEAD compares the actual index and worktree.
    sp.run(["git","-C",str(src),"diff","--exit-code","HEAD","--","."],check=True)
    run=lambda *a,**kw:sp.run([str(x) for x in a],check=True,**kw)
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)
        (root/"CMakeLists.txt").write_text(
            'cmake_minimum_required(VERSION 3.19)\nproject(OwnedQualification LANGUAGES C CXX)\n'
            'set(GGML_CUDA OFF)\nset(GGML_BUILD_TESTS OFF)\nset(GGML_BUILD_EXAMPLES OFF)\n'
            'add_subdirectory("${VENDOR_GGML}" ggml)\n')
        build=root/"build"
        run("cmake","-S",root,"-B",build,"-G","Ninja","-DCMAKE_BUILD_TYPE=Release",
            "-DBUILD_SHARED_LIBS=OFF","-DGGML_NATIVE=OFF","-DGGML_OPENMP=ON",
            "-DVENDOR_GGML="+str(src/"src/llama.cpp/ggml"),
            "-DCMAKE_PROJECT_INCLUDE="+str(HERE.parent/"sensenova_verify.cmake"),
            "-DBIOME_GGUF_VERIFY_SOURCE="+str(HERE/"sensenova_gguf_check.cpp"))
        run("cmake","--build",build,"--target","biome-verify-gguf","-j","2")
        exe=build/"bin/biome-verify-gguf"
        deps=sp.check_output(["ldd",str(exe)],text=True)
        if "libgomp.so" not in deps:raise RuntimeError("GNU OpenMP was not linked; not the failed configuration")
        f=Packing(); f.setUp()
        try:
            gp.pack(f.l,f.p,f.o,f.pins)
            run(exe,f.l,f.p,f.o,"bytes")
            # Change one projector tensor byte, not padding or quantization metadata.
            data=bytearray(f.o.read_bytes());off=data.index(b"012345");data[off]^=1
            damaged=root/"damaged.gguf";damaged.write_bytes(data)
            bad=sp.run([str(x) for x in (exe,f.l,f.p,damaged,"bytes")],capture_output=True,text=True)
            if bad.returncode==0 or "tensor contents differ" not in bad.stderr:
                raise RuntimeError("Incorrect result for the one-byte corrupted tensor")
        finally:f.doCleanups()
    print("PASS: exact release, Linux GNU/OpenMP link graph, four verified tensors and byte-corruption rejection")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("source",type=Path)
    main(p.parse_args().source.resolve())
