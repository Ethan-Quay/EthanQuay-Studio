# -*- coding: utf-8 -*-

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_sdw_calculator.py
import json
import math
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from sdw_calculator import calculate_sdw, result_text, SDWCalculator


class SDWCalculationTests(unittest.TestCase):
    def test_original_formula_uses_absolute_deltas_in_every_quadrant(self):
        for bx,by in ((3,4),(-3,4),(3,-4),(-3,-4)):
            with self.subTest(bx=bx,by=by):
                r=calculate_sdw('0','0',bx,by)
                self.assertEqual((r.dx,r.dy,r.distance),(3,4,5))
                self.assertAlmostEqual(r.cos_theta,.6)
                self.assertAlmostEqual(r.sin_theta,.8)
                self.assertIn('5.000 mm',result_text(r))
        r=calculate_sdw(10,20,10,70,'cm')
        self.assertEqual((r.distance,r.cos_theta,r.sin_theta,r.unit),(50,0,1,'cm'))

    def test_invalid_coincident_and_unrepresentable_input_is_rejected(self):
        for points in ((0,0,0,0),('',0,3,4),('abc',0,3,4),(math.nan,0,3,4),(0,math.inf,3,4),(-1e308,0,1e308,0)):
            with self.subTest(points=points),self.assertRaises(ValueError):
                calculate_sdw(*points)
        with self.assertRaises(ValueError):calculate_sdw(0,0,3,4,'km')

    def test_tiny_nonzero_distance_avoids_squared_underflow(self):
        r=calculate_sdw(0,0,3e-200,4e-200,'m')
        self.assertAlmostEqual(r.distance/1e-200,5)
        self.assertAlmostEqual(r.cos_theta,.6)
        self.assertAlmostEqual(r.sin_theta,.8)


class SDWPageTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'PUBLIC_SIM_DATA_HOME':self.folder.name})
        self.env.start()
        self.root=tk.Tk();self.root.withdraw()
        self.repo=Path(self.folder.name)/'formal';self.repo.mkdir()
        self.panel=SDWCalculator(self.root,protected_repo=lambda:str(self.repo));self.panel.pack(fill='both',expand=True)

    def tearDown(self):
        self.root.destroy();self.env.stop();self.folder.cleanup()

    def test_calculation_clipboard_dirty_input_and_reset(self):
        style=ttk.Style(self.root);style.configure('Primary.TButton',background='#123456')
        self.panel.load_example();self.root.update()
        self.assertEqual(self.panel.values['distance'].get(),'5.000 mm')
        self.assertTrue(self.panel.diagram.find_all())
        self.panel.copy_result()
        self.assertIn('cosθ',self.root.clipboard_get())
        self.assertEqual(style.lookup('Primary.TButton','background'),'#123456')
        self.panel.coordinates['bx'].set('6')
        self.assertIsNone(self.panel.result)
        self.assertTrue(all(str(b.cget('state'))=='disabled' for b in self.panel.export_buttons))
        self.assertEqual(self.panel.values['distance'].get(),'—')
        self.panel.reset()
        self.assertTrue(all(v.get()=='' for v in self.panel.coordinates.values()))

    def test_invalid_input_reports_error_without_keeping_previous_result(self):
        self.panel.load_example();self.panel.coordinates['by'].set('nan')
        with patch('sdw_calculator.messagebox.showerror') as error:
            self.assertFalse(self.panel.calculate());error.assert_called_once()
        self.assertIsNone(self.panel.result)

    def test_save_json_text_and_formal_repository_guard(self):
        self.panel.load_example()
        output=Path(self.folder.name)/'result.json'
        with patch('sdw_calculator.filedialog.asksaveasfilename',return_value=str(output)):
            self.panel.save_json()
        data=json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual((data['distance'],data['cos_theta'],data['sin_theta']),(5,.6,.8))
        with patch('sdw_calculator.filedialog.asksaveasfilename',return_value=str(output.with_suffix('.txt'))):
            self.panel.save_text()
        self.assertIn('sinθ',output.with_suffix('.txt').read_text(encoding='utf-8'))
        with patch('sdw_calculator.filedialog.asksaveasfilename',return_value=str(self.repo/'params.json')),patch('sdw_calculator.messagebox.showerror') as error:
            self.panel.save_json();error.assert_called_once()
        self.assertEqual(list(self.repo.iterdir()),[])


if __name__=='__main__':unittest.main(verbosity=2)
