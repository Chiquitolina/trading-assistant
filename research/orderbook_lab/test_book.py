import unittest
from .local_book import Book,Gap
class Tests(unittest.TestCase):
 def test_bridge(self):
  b=Book(dict(lastUpdateId=10,bids=[['99','2']],asks=[['101','1']]))
  self.assertFalse(b.apply(dict(U=8,u=9)))
  self.assertTrue(b.apply(dict(U=9,u=11,b=[],a=[])))
  self.assertAlmostEqual(b.features()['microprice'],100+1/3)
  b.apply(dict(U=12,u=12,pu=11,b=[['99','0'],['98','3']],a=[]))
  self.assertEqual(b.features()['bid'],98)
  with self.assertRaises(Gap):b.apply(dict(U=14,u=14,pu=13,b=[],a=[]))
 def test_missing_bridge(self):
  b=Book(dict(lastUpdateId=10,bids=[],asks=[]))
  with self.assertRaises(Gap):b.apply(dict(U=11,u=12))
