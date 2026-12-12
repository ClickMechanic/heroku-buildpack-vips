/* Write an uncompressed 8-bit TIFF of the given geometry.
 *
 * Pixel bytes are a sparse hole, so the file does not need a full
 * allocation of non-zero payload on disk. libtiff still records a scanline
 * of width * samples bytes.
 */
#include <tiffio.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

int
main(int argc, char **argv)
{
	if (argc != 5) {
		fprintf(stderr, "usage: %s path width height samples\n", argv[0]);
		return 2;
	}

	const char *path = argv[1];
	uint32_t width = (uint32_t) strtoul(argv[2], NULL, 10);
	uint32_t height = (uint32_t) strtoul(argv[3], NULL, 10);
	uint16_t samples = (uint16_t) strtoul(argv[4], NULL, 10);
	if (width == 0 || height == 0 || samples == 0) {
		fprintf(stderr, "width, height, and samples must be positive\n");
		return 2;
	}

	size_t scanline = (size_t) width * (size_t) samples;
	int zfd = open("/tmp/tiff-scanline-zeros", O_RDWR | O_CREAT, 0600);
	if (zfd < 0) {
		perror("open zeros");
		return 1;
	}
	if (ftruncate(zfd, (off_t) scanline) != 0) {
		perror("ftruncate");
		return 1;
	}
	unsigned char *zeros = mmap(NULL, scanline, PROT_READ | PROT_WRITE,
		MAP_SHARED, zfd, 0);
	if (zeros == MAP_FAILED) {
		perror("mmap");
		return 1;
	}
	zeros[0] = 0;
	zeros[scanline - 1] = 0;

	TIFF *tif = TIFFOpen(path, "w");
	if (!tif) {
		fprintf(stderr, "TIFFOpen %s failed\n", path);
		return 1;
	}
	TIFFSetField(tif, TIFFTAG_IMAGEWIDTH, width);
	TIFFSetField(tif, TIFFTAG_IMAGELENGTH, height);
	TIFFSetField(tif, TIFFTAG_SAMPLESPERPIXEL, samples);
	TIFFSetField(tif, TIFFTAG_BITSPERSAMPLE, (uint16_t) 8);
	TIFFSetField(tif, TIFFTAG_PHOTOMETRIC, PHOTOMETRIC_MINISBLACK);
	TIFFSetField(tif, TIFFTAG_PLANARCONFIG, PLANARCONFIG_CONTIG);
	TIFFSetField(tif, TIFFTAG_COMPRESSION, COMPRESSION_NONE);
	TIFFSetField(tif, TIFFTAG_SAMPLEFORMAT, SAMPLEFORMAT_UINT);
	TIFFSetField(tif, TIFFTAG_ROWSPERSTRIP, (uint32_t) 1);
	TIFFSetField(tif, TIFFTAG_ORIENTATION, ORIENTATION_TOPLEFT);

	for (uint32_t y = 0; y < height; y++) {
		if (TIFFWriteScanline(tif, zeros, y, 0) < 0) {
			fprintf(stderr, "TIFFWriteScanline failed at row %u\n", y);
			TIFFClose(tif);
			return 1;
		}
	}
	TIFFClose(tif);
	munmap(zeros, scanline);
	close(zfd);
	return 0;
}
