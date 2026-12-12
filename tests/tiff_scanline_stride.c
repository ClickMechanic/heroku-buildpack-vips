/* Load a TIFF with the libvips this buildpack vendors and require that a
 * prepared region steps between rows by the real scanline size.
 *
 * A scanline that does not fit in a signed 32-bit length must be rejected
 * before a region is published with a wrapped stride. A scanline that does
 * fit must still load, and its stride must address the next row inside the
 * pixel buffer.
 *
 * The disc threshold is raised before libvips caches it so a large image is
 * prepared in memory. Spilling that image to a temporary file can fail on
 * its own and would hide a wrapped in-memory stride.
 */
#include <vips/vips.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int
prepare_region(const char *path, VipsImage **im_out, VipsRegion **reg_out)
{
	VipsImage *im;

	if (vips_tiffload(path, &im, NULL)) {
		fprintf(stderr, "tiffload rejected %s: %s\n",
			path, vips_error_buffer());
		vips_error_clear();
		return 1;
	}

	VipsRegion *reg = vips_region_new(im);
	VipsRect rect;

	rect.left = 0;
	rect.top = 0;
	rect.width = im->Xsize;
	rect.height = im->Ysize;
	if (vips_region_prepare(reg, &rect)) {
		fprintf(stderr, "region prepare rejected %s: %s\n",
			path, vips_error_buffer());
		vips_error_clear();
		g_object_unref(reg);
		g_object_unref(im);
		return 1;
	}

	*im_out = im;
	*reg_out = reg;
	return 0;
}

static int
stride_is_inside_buffer(VipsImage *im, VipsRegion *reg)
{
	size_t true_line = VIPS_IMAGE_SIZEOF_LINE(im);
	size_t step = (size_t) reg->bpl;
	size_t buffer_bytes = true_line * (size_t) reg->valid.height;

	if (reg->bpl < 0 || step != true_line) {
		fprintf(stderr,
			"row stride leaves the pixel buffer: bpl=%d step=%zu scanline=%zu buffer=%zu (%dx%d, %d bands)\n",
			reg->bpl, step, true_line, buffer_bytes,
			im->Xsize, im->Ysize, im->Bands);
		return 0;
	}

	if (reg->valid.width != im->Xsize || reg->valid.height < 1 ||
		reg->data == NULL) {
		fprintf(stderr, "prepared region does not cover the scanline\n");
		return 0;
	}

	/* Touch the first and last byte of the prepared buffer. */
	volatile unsigned char sink = reg->data[0];
	sink ^= reg->data[buffer_bytes - 1];
	(void) sink;
	return 1;
}

int
main(int argc, char **argv)
{
	if (argc != 3 ||
		(strcmp(argv[1], "safe") != 0 && strcmp(argv[1], "overflow") != 0)) {
		fprintf(stderr, "usage: %s safe|overflow tiff\n", argv[0]);
		return 2;
	}

	/* Parsed as a number plus a unit. Keep the image in memory. */
	setenv("VIPS_DISC_THRESHOLD", "100 g", 1);

	if (vips_init(argv[0])) {
		fprintf(stderr, "vips_init failed\n");
		return 2;
	}

	const int overflow = strcmp(argv[1], "overflow") == 0;
	VipsImage *im = NULL;
	VipsRegion *reg = NULL;
	int rejected = prepare_region(argv[2], &im, &reg);

	if (rejected) {
		if (overflow) {
			fprintf(stderr, "overflow scanline rejected without a wrapped region\n");
			return 0;
		}
		fprintf(stderr, "ordinary TIFF was rejected\n");
		return 1;
	}

	int ok = stride_is_inside_buffer(im, reg);
	g_object_unref(reg);
	g_object_unref(im);
	if (!ok)
		return 1;
	if (overflow) {
		/* A wider stride type may legally represent the scanline.
		 * A wrapped signed stride must not.
		 */
		fprintf(stderr, "overflow scanline kept a stride inside the buffer\n");
	}
	return 0;
}
