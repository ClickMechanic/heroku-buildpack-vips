/*
 * Drives the libvips SVG loaders shipped in this buildpack.
 * The render path is the library itself; this file only chooses which
 * loader receives the document.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vips/vips.h>

static char *
read_file(const char *path, size_t *len)
{
	FILE *f;
	long n;
	char *buf;

	f = fopen(path, "rb");
	if (!f)
		return NULL;
	if (fseek(f, 0, SEEK_END) != 0) {
		fclose(f);
		return NULL;
	}
	n = ftell(f);
	if (n < 0) {
		fclose(f);
		return NULL;
	}
	rewind(f);
	buf = malloc((size_t) n + 1);
	if (!buf) {
		fclose(f);
		return NULL;
	}
	if (fread(buf, 1, (size_t) n, f) != (size_t) n) {
		free(buf);
		fclose(f);
		return NULL;
	}
	fclose(f);
	buf[n] = '\0';
	*len = (size_t) n;
	return buf;
}

static int
write_out(VipsImage *im, const char *path)
{
	if (vips_image_write_to_file(im, path, NULL)) {
		fprintf(stderr, "%s\n", vips_error_buffer());
		return 1;
	}
	return 0;
}

int
main(int argc, char **argv)
{
	const char *mode;
	const char *input;
	const char *output;
	size_t len = 0;
	char *data = NULL;
	VipsImage *out = NULL;
	VipsSource *source = NULL;
	int status = 0;

	if (argc != 4) {
		fprintf(stderr, "usage: %s file|buffer|string|source input output\n", argv[0]);
		return 2;
	}
	mode = argv[1];
	input = argv[2];
	output = argv[3];

	if (VIPS_INIT(argv[0]))
		return 2;

	if (strcmp(mode, "file") == 0) {
		if (vips_svgload(input, &out, NULL))
			status = 1;
	} else if (strcmp(mode, "buffer") == 0 || strcmp(mode, "string") == 0) {
		data = read_file(input, &len);
		if (!data) {
			fprintf(stderr, "could not read %s\n", input);
			status = 2;
		} else if (strcmp(mode, "buffer") == 0) {
			if (vips_svgload_buffer(data, len, &out, NULL))
				status = 1;
		} else if (vips_svgload_string(data, &out, NULL)) {
			status = 1;
		}
	} else if (strcmp(mode, "source") == 0) {
		source = vips_source_new_from_file(input);
		if (!source) {
			status = 1;
		} else if (vips_svgload_source(source, &out, NULL)) {
			status = 1;
		}
	} else {
		fprintf(stderr, "unknown mode %s\n", mode);
		status = 2;
	}

	if (status == 1)
		fprintf(stderr, "%s\n", vips_error_buffer());
	if (status == 0 && out)
		status = write_out(out, output);

	if (out)
		g_object_unref(out);
	if (source)
		g_object_unref(source);
	free(data);
	vips_shutdown();
	return status;
}
