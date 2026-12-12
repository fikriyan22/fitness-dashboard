"""Mocked global generator contract; no live DB or external AI calls."""
import copy
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


def intake():
    return {'frequency': 3, 'location': 'home', 'equipmentDetail': 'home_db_only',
            'equipmentContext': {'dumbbellKg': [2, 4, 6, 8]}, 'focus': 'balanced'}


def movement(name='Dumbbell Floor Press'):
    return {'name': name, 'equipment': 'dumbbell', 'equipmentId': 'dumbbell',
            'type': 'compound', 'sets': 3, 'reps': '8-12', 'rir': '2-3',
            'restSeconds': 90, 'load': 'Estimate: 2 kg per hand',
            'note': 'Keep forearms vertical. Exhale as you press.',
            'selectionReason': 'Build pressing strength through a controlled range.'}


def valid():
    workouts = []
    for id_, day in zip(['full_body_a', 'full_body_b', 'full_body_c'], ['Senin', 'Rabu', 'Jumat']):
        ex = movement()
        ex['variants'] = [movement('Dumbbell Neutral Floor Press'), movement('Dumbbell Close-Grip Floor Press')]
        workouts.append({'id': id_, 'day': day, 'dayId': day, 'name': id_.replace('_', ' ').title(),
                         'subtitle': 'Pressing strength', 'rest': 'Rest: 90s', 'exercises': [ex, copy.deepcopy(ex), copy.deepcopy(ex)]})
    return {'title': 'Strength Foundation', 'splitName': '3-Day Full Body', 'workouts': workouts}


class GeneratorTests(unittest.TestCase):
    def run_provider(self, outputs, profile=None):
        calls = []
        def urlopen(req, data=None, timeout=None):
            calls.append(json.loads(data))
            value = outputs[min(len(calls)-1, len(outputs)-1)]
            return io.BytesIO(json.dumps({'choices': [{'message': {'content': json.dumps(value)}, 'finish_reason': 'stop'}]}).encode())
        with patch.object(server, 'ai_provider_chain', return_value=[{'name': 'mock', 'url': 'http://test.invalid', 'model': 'mock', 'key_env': 'MOCK'}, {'name': 'second', 'url': 'http://test.invalid', 'model': 'mock', 'key_env': 'MOCK'}]), patch.object(server, 'env_key', return_value='not-a-credential'), patch.object(server, 'provider_urlopen', side_effect=urlopen):
            result, err = server.request_ai_prescription(profile or intake())
        return result, err, calls

    def test_valid(self):
        result, err, calls = self.run_provider([valid()])
        self.assertIsNone(err)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['schemaVersion'], 2)
        self.assertIn('note', result['rotations']['full_body_a_0'][1])
        self.assertIn('Program Focus', result['rationale'])

    def test_repair_once(self):
        bad = valid(); bad['workouts'][1]['id'] = 'full_body_a'
        result, err, calls = self.run_provider([bad, valid()])
        self.assertIsNone(err); self.assertIsNotNone(result); self.assertEqual(len(calls), 2)
        self.assertIn('workouts', calls[1]['messages'][-1]['content'])

    def test_two_invalid_fail_without_provider_multiplied_repairs(self):
        result, err, calls = self.run_provider([{}])
        self.assertIsNone(result); self.assertIn('validation', err.lower()); self.assertEqual(len(calls), 2)

    def test_missing_equipment_clarifies_without_inference(self):
        profile = intake(); del profile['equipmentContext']
        result, err, calls = self.run_provider([valid()], profile)
        self.assertIsNone(err); self.assertEqual(result['status'], 'needs_clarification'); self.assertEqual(calls, [])

    def test_dumbbell_per_hand(self):
        result, err, _ = self.run_provider([valid()])
        self.assertIn('per hand', result['workouts'][0]['exercises'][0]['load'])

    def test_grounded_load_exact_identity_only(self):
        profile = intake(); profile['confirmedLoads'] = [{'name': 'Dumbbell Floor Press', 'equipmentId': 'dumbbell', 'kg': 8, 'unit': 'kg_per_hand', 'reps': 10, 'rir': 2, 'confirmed': True}]
        result, err, _ = self.run_provider([valid()], profile)
        self.assertIn('6 kg per hand', result['workouts'][0]['exercises'][0]['load'])
        self.assertIn('2 kg per hand', result['rotations']['full_body_a_0'][1]['load'])

    def test_prompt_no_inferred_diagnoses_or_false_identity(self):
        profile = intake(); profile.update({'joints': {'back': True}, 'notes': 'back discomfort', 'daily': {'private': True}, 'history': ['private'], 'bf': 20})
        result, err, calls = self.run_provider([valid()], profile)
        text = json.dumps(calls[0]['messages'])
        for forbidden in ['Board-Certified', 'Lumbar Disc Herniation', 'private']:
            self.assertNotIn(forbidden, text)
        self.assertIn('reported', text.lower()); self.assertIn('untrusted', text.lower())

    def test_strict_schema_and_restrictions(self):
        from prescription import validate_prescription
        for field, value in [('sets', True), ('reps', 10), ('rir', '9'), ('restSeconds', 0), ('note', ''), ('load', ''), ('equipment', 'cable')]:
            bad = valid(); bad['workouts'][0]['exercises'][0][field] = value
            self.assertTrue(validate_prescription(bad, intake()), field)
        bad = valid(); bad['workouts'][0]['exercises'][0]['variants'][0]['note'] = ''
        self.assertTrue(validate_prescription(bad, intake()))

    def test_superset_totals(self):
        from prescription import finalize_prescription
        rx = valid(); ex = rx['workouts'][0]['exercises'][0]
        ex.update({'superset': True, 'ss': 'Dumbbell Curl', 'ssEquipment': 'dumbbell', 'ssEquipmentId': 'dumbbell'})
        out = finalize_prescription(rx, intake())
        self.assertEqual(out['workouts'][0]['totalExercises'], 4)
        self.assertEqual(out['workouts'][0]['totalSets'], 12)


if __name__ == '__main__':
    unittest.main()
