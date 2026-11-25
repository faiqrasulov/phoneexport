"""Entry point of the packaged PhoneHarbor.app (PyInstaller).

The same executable also serves as the PDF helper process: `PhoneHarbor --pdf-worker in.html out.pdf`.
"""
import sys

if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--pdf-worker":
        from pathlib import Path

        from phoneharbor.pdf import render

        print(render(Path(sys.argv[2]), Path(sys.argv[3])))
        sys.exit(0)
    from phoneharbor.__main__ import main

    main()
