from math import log, sqrt
from unittest import TestCase

import numpy as np


class ParsedExpression:
    def __init__(self, expression, fileName):
        self.lambdaExpression = compile(expression, "<string>", mode="eval")
        self.fileName = fileName
        

    def evaluate(self, params):
        return eval(self.lambdaExpression, {"log": log, "sqrt": sqrt, "params": params})

class ParsedExpressionUnitTests(TestCase):
    def test_ParsedExpression(self):
        
        return  self.assertEqual(
                    7.105170185988092,
                    ParsedExpression("sqrt(params[0])/(4) + log(params[2])", None).evaluate([100,5j, 100]),
                )

