#! /usr/bin/env python
# -*- coding: iso-8859-1 -*-

"""
Copyright (C) 2014-2025 Armin Straub, http://arminstraub.com
"""

"""
This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 3 of the License, or
(at your option) any later version.
"""

from setuptools import setup
from setuptools.command.build_py import build_py


class build_py_with_changelog(build_py):
    """Bundle the combined changelog (CHANGELOG.md plus newer commits)."""

    def run(self):
        build_py.run(self)
        try:
            import sys
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from packaging.build_changelog import main as build_changelog
            build_changelog(["-o", os.path.join(self.build_lib, "krop", "CHANGELOG.generated.md")])
            build_changelog(["--module", "-o", os.path.join(self.build_lib, "krop", "CHANGELOG.generated.md")])
        except Exception as err:  # the plain CHANGELOG.md is still shipped
            print("changelog: could not build the combined changelog: %s" % err)



try:
    from setuptools.command.editable_wheel import editable_wheel
except ImportError:  # older setuptools: no editable wheel step
    editable_wheel = None

if editable_wheel is not None:
    class editable_wheel_with_changelog(editable_wheel):
        """Editable installs run from the checkout, which reads git live."""

        def run(self):
            editable_wheel.run(self)
            try:
                import sys
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                from packaging.build_changelog import main as build_changelog
                build_changelog(["--module"])
            except Exception as err:
                print("changelog: could not build the combined changelog: %s" % err)


# Automatically determine version from first line of ChangeLog file
import os
import re
with open('ChangeLog') as f:
    s = f.readline()
    version = re.search('\((.*)\)', s).group(1)

# Update version in version.py
with open('krop/version.py', 'w') as f:
    f.write("__version__ = '%s'\n" % (version,))


setup(
        name = 'krop',
        version = version,
        author = 'Armin Straub',
        author_email = 'mail@arminstraub.com',
        url = 'https://arminstraub.com/software/krop',
        description = 'kroppy: a tool to crop PDF files',
        long_description = 'kroppy is a simple graphical tool to crop the pages of PDF files. It is written in Python and relies on PyQt and PyMuPDF (or a suitable subset of pypdf/pikepdf/python-poppler-qt) for its functionality. A unique feature of kroppy is its ability to automatically split pages into subpages to fit the limited screen size of devices such as eReaders. This is particularly useful, if your eReader does not support convenient scrolling.',
        # this is redundant but the egg/wheel produced by setuptools otherwise reports "License: UNKNOWN"
        license = 'GPL-3.0-or-later',
        keywords = 'pdf crop ereader',
        packages = ['krop'],
        cmdclass = dict(
            {'build_py': build_py_with_changelog},
            **({'editable_wheel': editable_wheel_with_changelog} if editable_wheel is not None else {}),
        ),
        # PyQt6 is the GUI. pymupdf crops, renders, and analyzes.
        # pikepdf and numpy are required by analysis and by hard-crop.
        # Pillow is required by hard-crop (CCITT and JPEG pixels).
        install_requires = [
            'PyQt6',
            'pymupdf',
            'pikepdf',
            'numpy',
            'scipy',
            'Pillow>=8',
        ],
        entry_points = {
            'console_scripts': [
                'kroppy = krop.__main__:main',
                'krop = krop.__main__:main',
                'krop-trimall = krop.__main__:main',
                'kroppyctl = krop.ctl:main',
            ]
        },
        data_files = [
            ('share/applications', ['com.arminstraub.krop.desktop']),
            ('share/man/man1', ['kroppy.1', 'krop.1']),
            ('share/metainfo', ['com.arminstraub.krop.metainfo.xml']),
            ('share/icons/hicolor/scalable/apps', ['com.arminstraub.krop.svg']),
            ('share/kroppy', ['CHANGELOG.md']),
        ],
        # https://pypi.org/classifiers/
        classifiers = [
            'Development Status :: 4 - Beta',
            'License :: OSI Approved :: GNU General Public License v3 or later (GPLv3+)',
            'Topic :: Utilities',
            'Intended Audience :: End Users/Desktop',
            'Programming Language :: Python :: 3',
            'Environment :: X11 Applications :: Qt',
        ],
)
