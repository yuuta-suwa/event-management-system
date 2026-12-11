"""Strict Numbers/independent-ledger CSV adapter for a DEMO only. CSV provenance is not proof of authenticity."""
from __future__ import annotations
import csv
import io
import re

FIELDS = ('staff_id','period','business','workdays','verified_results','approved_expenses_yen','planned_net_yen')

class ExternalCsvError(ValueError):
    pass


def parse_independent_csv(raw: bytes) -> list[dict]:
    if not raw or len(raw) > 512 * 1024:
        raise ExternalCsvError('CSVは1バイト以上512KB以下で指定してください')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ExternalCsvError('CSVはUTF-8 (BOM可) で保存してください') from exc
    try:
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        if not reader.fieldnames or tuple(reader.fieldnames) != FIELDS:
            raise ExternalCsvError('CSV列が定義と一致しません: ' + ','.join(FIELDS))
        result = []
        seen=set()
        for index, row in enumerate(reader, 2):
            if index > 501:
                raise ExternalCsvError('CSVは500行までです')
            if None in row:
                raise ExternalCsvError(f'{index}行目の列数が不正です')
            staff = (row['staff_id'] or '').strip()
            period = (row['period'] or '').strip()
            business = (row['business'] or '').strip()
            if not re.fullmatch(r'[\w-]{2,64}',staff,flags=re.ASCII):
                raise ExternalCsvError(f'{index}行目のスタッフIDが不正です')
            if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',period):
                raise ExternalCsvError(f'{index}行目の対象年月が不正です')
            if not business or len(business)>60 or business.startswith(('=','+','@','\t')):
                raise ExternalCsvError(f'{index}行目の事業名が不正です')
            key=(staff,period,business)
            if key in seen:
                raise ExternalCsvError(f'{index}行目に同一スタッフ・年月・事業の重複があります')
            seen.add(key)
            nums={}
            for field in FIELDS[3:]:
                value=(row[field] or '').strip()
                if not re.fullmatch(r'\d{1,12}',value):
                    raise ExternalCsvError(f'{index}行目の{field}は0以上の整数で入力してください')
                nums[field]=int(value)
            result.append({'staff_id':staff,'period':period,'business':business,**nums})
    except csv.Error as exc:
        raise ExternalCsvError('CSVの読込に失敗しました') from exc
    if not result:
        raise ExternalCsvError('CSVにデータがありません')
    return result


def differences(statement: dict, imported: dict):
    expected = {'workdays':int(statement['workdays']),
                'verified_results':int(statement['verified_results']),
                'approved_expenses_yen':int(statement['approved_expenses_yen']),
                'planned_net_yen':int(statement['planned_net_yen'])}
    return {k: {'app':value, 'external':int(imported[k]), 'difference':int(imported[k])-value}
            for k,value in expected.items() if int(imported[k]) != value}
