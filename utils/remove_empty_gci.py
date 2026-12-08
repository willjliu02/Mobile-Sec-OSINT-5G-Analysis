import csv
import os

def read_csv(in_file, out_file):
    with open(in_file, 'r') as file:
        reader = csv.reader(file)
        headers = next(reader)
        gci_idx = headers.index('gci')
        if gci_idx == -1:
            raise ValueError('gci column not found')

        with open(out_file, 'w') as out_file:
            writer = csv.writer(out_file)
            writer.writerow(headers)
            for row in reader:
                if row[gci_idx] == '':
                    continue
                writer.writerow(row)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--in_file', type=str, required=True)
    parser.add_argument('--out_file', type=str)
    args = parser.parse_args()
    read_csv(args.in_file, args.out_file or args.in_file.replace('.csv', '_clean.csv'))