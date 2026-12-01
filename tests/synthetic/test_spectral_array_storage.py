#!/usr/bin/env python3
"""Synthetic tests for precision-preserving spectral array storage."""

from __future__ import annotations

import tempfile
import zipfile
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from src.spectral.extract_procspec_arrays import (
    compare_txt_arrays,
    extract_proc_spec,
    read_npz,
)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="distichus_array_test_") as directory:
        root = Path(directory)
        archive_path = root / "SYNTH_01.ProcSpec"
        xml = """<root>
<com.oceanoptics.spectrasuite.processors.ProcessedSpectrumCertificate>
<yUnits class="com.oceanoptics.spectrasuite.unitdescriptors.CountsIntensityDescriptor"/>
</com.oceanoptics.spectrasuite.processors.ProcessedSpectrumCertificate>
<com.oceanoptics.spectrasuite.processors.ProcessedSpectrumCertificate>
<yUnits class="com.oceanoptics.spectrasuite.unitdescriptors.ReflectionIntensityDescriptor"/>
<processedPixels><double>-1.25</double><double>2.5</double><double>3.75</double></processedPixels>
</com.oceanoptics.spectrasuite.processors.ProcessedSpectrumCertificate>
<channelWavelengths><double>300.0</double><double>304.0</double><double>308.0</double></channelWavelengths>
</root>"""
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("ps_synthetic.xml", xml)

        extracted = extract_proc_spec(archive_path)
        assert extracted.reflection.dtype == np.float64
        assert extracted.wavelengths.dtype == np.float64
        assert extracted.certificate_ordinal == 2
        assert extracted.reflection.tolist() == [-1.25, 2.5, 3.75]

        txt_path = root / "SYNTH_01.txt"
        txt_path.write_text(
            "SpectraSuite Data File\n"
            ">>>>>Begin Processed Spectral Data<<<<<\n"
            "300.00001\t-1.2501\n304.00001\t2.5001\n308.00001\t3.7501\n"
            ">>>>>End Processed Spectral Data<<<<<\n",
            encoding="utf-8",
        )
        comparison = compare_txt_arrays(extracted, txt_path)
        assert comparison["within_tolerance"] is True

        artifact_path = root / "synthetic.npz"
        np.savez_compressed(
            artifact_path,
            wavelength=extracted.wavelengths,
            reflection=extracted.reflection,
        )
        wavelength, reflection = read_npz(artifact_path)
        assert np.array_equal(wavelength, extracted.wavelengths)
        assert np.array_equal(reflection, extracted.reflection)

        # The storage reader must reject an accidental float32 downcast.
        bad_path = root / "bad.npz"
        np.savez(bad_path, wavelength=extracted.wavelengths.astype(np.float32), reflection=extracted.reflection)
        try:
            read_npz(bad_path)
        except ValueError:
            pass
        else:
            raise AssertionError("float32 artifact was accepted")

    print("synthetic_spectral_array_storage_tests: PASS")


if __name__ == "__main__":
    main()
