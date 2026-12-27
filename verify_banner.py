"""Run the production UIA probe and action logic against our own WPF window only."""
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    from package import csharp_compiler
    root = Path(__file__).resolve().parent
    net = Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319"
    libraries = ("UIAutomationClient", "UIAutomationTypes", "WindowsBase",
                 "PresentationCore", "PresentationFramework")
    refs = ["/r:"+str(net/"WPF"/(name+".dll")) for name in libraries]
    with tempfile.TemporaryDirectory() as temp:
        exe = Path(temp)/"BannerFixture.exe"
        subprocess.run([*csharp_compiler(),"/nologo","/codepage:65001","/optimize+",
                        "/main:Fixture","/r:"+str(net/"System.Xaml.dll"),"/out:"+str(exe),*refs,
                        root/"src/FeishuBanner.cs",root/"BannerFixture.cs"],check=True)
        result = subprocess.run([exe],capture_output=True,timeout=35,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        print(result.stdout.decode(errors="replace"),end="")
        if result.returncode or result.stdout.count(b"PASS ") != 11:
            raise RuntimeError(result.stderr.decode(errors="replace") or str(result.returncode))


if __name__ == "__main__":
    main()
