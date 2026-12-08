import csv
import os

def get_field(in_file, field, idx = None):
    with open(in_file, 'r') as file:
        reader = csv.reader(file)
        headers = next(reader)
        field_idx = headers.index(field)
        if field_idx == -1:
            raise ValueError('field, {field} not found')

        for i, row in enumerate(reader):
            if idx is None:
                print(f"{i}: {row[field_idx]}")
            elif i == idx:
                print(f"{i}: {row[field_idx]}")
                break

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--in_file', type=str, required=True)
    parser.add_argument('-f', '--field', type=str, required=True)
    parser.add_argument('-i', '--idx', type=int, required=False)
    args = parser.parse_args()
    get_field(args.in_file, args.field, args.idx)